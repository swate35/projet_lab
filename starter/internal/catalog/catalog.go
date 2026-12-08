// Package catalog contient la logique métier : il assemble les données de
// l'API (stars, événements, lieux), les met en cache, filtre et calcule des
// statistiques. Il ne connaît ni HTTP côté navigateur, ni HTML.
package catalog

import (
	"context"
	"fmt"
	"sort"
	"strings"
	"sync"
	"time"

	"hype-app/internal/hype"
)

// EventView : un événement avec son lieu déjà résolu (relation event → venue).
type EventView struct {
	hype.Event
	Venue hype.Venue
}

// StarView : une star avec ses événements (relation star → events).
type StarView struct {
	hype.Star
	Events []EventView
}

func (s StarView) Upcoming() int {
	n := 0
	for _, e := range s.Events {
		if e.Status == "upcoming" {
			n++
		}
	}
	return n
}

type Snapshot struct {
	Stars      []StarView
	ByID       map[int]*StarView
	Venues     map[int]hype.Venue
	Categories []hype.Category
	FetchedAt  time.Time
}

// API est l'interface dont le catalogue a besoin : on peut la simuler en test.
type API interface {
	Stars(ctx context.Context) ([]hype.Star, error)
	Events(ctx context.Context) ([]hype.Event, error)
	Venues(ctx context.Context) ([]hype.Venue, error)
	Categories(ctx context.Context) ([]hype.Category, error)
}

// Store garde un instantané en cache et le rafraîchit après TTL.
// Si l'API tombe, on continue de servir l'ancien instantané (« stale »).
type Store struct {
	api API
	ttl time.Duration

	mu   sync.Mutex
	snap *Snapshot
}

func NewStore(api API, ttl time.Duration) *Store { return &Store{api: api, ttl: ttl} }

// Get renvoie l'instantané, et stale=true si l'API est en panne et qu'on sert un ancien cache.
func (s *Store) Get(ctx context.Context) (snap *Snapshot, stale bool, err error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.snap != nil && time.Since(s.snap.FetchedAt) < s.ttl {
		return s.snap, false, nil
	}
	fresh, err := s.fetch(ctx)
	if err != nil {
		if s.snap != nil {
			return s.snap, true, nil
		}
		return nil, false, err
	}
	s.snap = fresh
	return fresh, false, nil
}

// fetch récupère les données nécessaires au catalogue puis construit l'instantané.
func (s *Store) fetch(ctx context.Context) (*Snapshot, error) {
	stars, err := s.api.Stars(ctx)
	if err != nil {
		return nil, fmt.Errorf("récupérer les stars : %w", err)
	}
	events, err := s.api.Events(ctx)
	if err != nil {
		return nil, fmt.Errorf("récupérer les événements : %w", err)
	}
	venues, err := s.api.Venues(ctx)
	if err != nil {
		return nil, fmt.Errorf("récupérer les lieux : %w", err)
	}
	categories, err := s.api.Categories(ctx)
	if err != nil {
		return nil, fmt.Errorf("récupérer les catégories : %w", err)
	}
	return build(stars, events, venues, categories), nil
}

func build(stars []hype.Star, events []hype.Event, venues []hype.Venue, cats []hype.Category) *Snapshot {
	snap := &Snapshot{ByID: map[int]*StarView{}, Venues: map[int]hype.Venue{}, Categories: cats, FetchedAt: time.Now()}
	for _, v := range venues {
		snap.Venues[v.ID] = v
	}
	snap.Stars = make([]StarView, len(stars))
	for i, st := range stars {
		snap.Stars[i] = StarView{Star: st}
		snap.ByID[st.ID] = &snap.Stars[i]
	}
	for _, e := range events {
		if sv, ok := snap.ByID[e.StarID]; ok {
			sv.Events = append(sv.Events, EventView{Event: e, Venue: snap.Venues[e.VenueID]})
		}
	}
	for i := range snap.Stars {
		sort.Slice(snap.Stars[i].Events, func(a, b int) bool {
			return snap.Stars[i].Events[a].StartsAt.Before(snap.Stars[i].Events[b].StartsAt)
		})
	}
	return snap
}

// ---------- Filtres ----------

type Filter struct {
	Query        string
	Category     string
	DebutMin     int
	DebutMax     int
	Country      string // code pays d'un lieu où la star se produit
	UpcomingOnly bool   // au moins un événement à venir
	Solo         string // "solo", "groupe" ou ""
	Sort         string // "name", "aura", "followers"
}

var accents = strings.NewReplacer(
	"á", "a", "à", "a", "â", "a", "ä", "a",
	"ç", "c",
	"é", "e", "è", "e", "ê", "e", "ë", "e",
	"í", "i", "ì", "i", "î", "i", "ï", "i",
	"ó", "o", "ò", "o", "ô", "o", "ö", "o",
	"ú", "u", "ù", "u", "û", "u", "ü", "u",
	"ñ", "n", "œ", "oe", "’", "'",
)

func normalize(s string) string {
	return accents.Replace(strings.ToLower(strings.TrimSpace(s)))
}

// match indique si une star passe tous les filtres.
func (f Filter) match(s StarView) bool {
	if f.Category != "" && !strings.EqualFold(f.Category, s.Category) {
		return false
	}
	if f.DebutMin != 0 && s.DebutYear < f.DebutMin {
		return false
	}
	if f.DebutMax != 0 && s.DebutYear > f.DebutMax {
		return false
	}
	if f.Solo == "solo" && len(s.Members) != 0 {
		return false
	}
	if f.Solo == "groupe" && len(s.Members) == 0 {
		return false
	}
	if f.UpcomingOnly {
		upcoming := false
		for _, event := range s.Events {
			if event.Status == "upcoming" {
				upcoming = true
				break
			}
		}
		if !upcoming {
			return false
		}
	}
	if f.Country != "" {
		found := false
		for _, event := range s.Events {
			if strings.EqualFold(f.Country, event.Venue.CountryCode) {
				found = true
				break
			}
		}
		if !found {
			return false
		}
	}
	query := normalize(f.Query)
	if query != "" {
		if strings.Contains(normalize(s.Name), query) ||
			strings.Contains(normalize(s.Genre), query) {
			return true
		}
		for _, member := range s.Members {
			if strings.Contains(normalize(member), query) {
				return true
			}
		}
		for _, event := range s.Events {
			if strings.Contains(normalize(event.Venue.City), query) ||
				strings.Contains(normalize(event.Venue.Country), query) {
				return true
			}
		}
		return false
	}
	return true
}

func (snap *Snapshot) Find(f Filter) []StarView {
	out := []StarView{}
	for _, s := range snap.Stars {
		if f.match(s) {
			out = append(out, s)
		}
	}
	switch f.Sort {
	case "aura":
		sort.SliceStable(out, func(i, j int) bool { return out[i].Aura > out[j].Aura })
	case "followers":
		sort.SliceStable(out, func(i, j int) bool { return out[i].Followers > out[j].Followers })
	default:
		sort.SliceStable(out, func(i, j int) bool { return normalize(out[i].Name) < normalize(out[j].Name) })
	}
	return out
}

// Countries liste les pays où ont lieu des événements (pour le filtre).
func (snap *Snapshot) Countries() []hype.Venue {
	seen := map[string]hype.Venue{}
	for _, v := range snap.Venues {
		if v.CountryCode != "XX" {
			seen[v.CountryCode] = v
		}
	}
	out := []hype.Venue{}
	for _, v := range seen {
		out = append(out, v)
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Country < out[j].Country })
	return out
}

// ---------- Statistiques ----------

type Count struct {
	Label string
	N     int
}

func top(m map[string]int, n int) []Count {
	out := []Count{}
	for k, v := range m {
		out = append(out, Count{k, v})
	}
	sort.Slice(out, func(i, j int) bool {
		if out[i].N != out[j].N {
			return out[i].N > out[j].N
		}
		return out[i].Label < out[j].Label
	})
	if n > 0 && len(out) > n {
		out = out[:n]
	}
	return out
}

// EventsByCountry compte les événements par pays et garde les n premiers.
func (snap *Snapshot) EventsByCountry(n int) []Count {
	counts := map[string]int{}
	for _, star := range snap.Stars {
		for _, event := range star.Events {
			if country := strings.TrimSpace(event.Venue.Country); country != "" {
				counts[country]++
			}
		}
	}
	return top(counts, n)
}

// EventsByStatus compte les événements par statut.
func (snap *Snapshot) EventsByStatus() []Count {
	counts := map[string]int{}
	for _, star := range snap.Stars {
		for _, event := range star.Events {
			if event.Status != "" {
				counts[event.Status]++
			}
		}
	}
	return top(counts, 0)
}

func (snap *Snapshot) AllEvents(status string) []EventView {
	out := []EventView{}
	for _, s := range snap.Stars {
		for _, e := range s.Events {
			if status == "" || e.Status == status {
				out = append(out, e)
			}
		}
	}
	sort.Slice(out, func(i, j int) bool { return out[i].StartsAt.Before(out[j].StartsAt) })
	return out
}
