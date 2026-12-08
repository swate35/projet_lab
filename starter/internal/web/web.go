// Package web contient les handlers HTTP de NOTRE application (le « front »
// rendu côté serveur). Il lit les données via le catalogue, jamais directement
// via l'API.
package web

import (
	"bytes"
	"context"
	"fmt"
	"html/template"
	"log"
	"net/http"
	"strconv"
	"strings"
	"time"

	"hype-app/internal/catalog"
)

type App struct {
	store *catalog.Store
	tmpl  map[string]*template.Template
	paris *time.Location
}

func New(store *catalog.Store, templatesDir string) (*App, error) {
	paris, err := time.LoadLocation("Europe/Paris")
	if err != nil {
		return nil, err
	}
	a := &App{store: store, tmpl: map[string]*template.Template{}, paris: paris}
	funcs := template.FuncMap{
		"date": func(t time.Time) string {
			mois := []string{"janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."}
			t = t.In(paris)
			return fmt.Sprintf("%d %s %d, %02dh%02d", t.Day(), mois[t.Month()-1], t.Year(), t.Hour(), t.Minute())
		},
		"price": func(p float64) string {
			if p == 0 {
				return "Gratuit"
			}
			return strings.Replace(fmt.Sprintf("%.2f €", p), ".", ",", 1)
		},
		"num": thousands,
		"status": func(s string) string {
			return map[string]string{"upcoming": "À venir", "ongoing": "En cours", "past": "Passé", "cancelled": "Annulé"}[s]
		},
		"sel": func(a, b string) template.HTMLAttr {
			if a == b {
				return "selected"
			}
			return ""
		},
	}
	for _, page := range []string{"index", "star", "carte", "stats", "error"} {
		t, err := template.New("").Funcs(funcs).ParseFiles(templatesDir+"/layout.html", templatesDir+"/"+page+".html")
		if err != nil {
			return nil, fmt.Errorf("template %s : %w", page, err)
		}
		a.tmpl[page] = t
	}
	return a, nil
}

func thousands(n int64) string {
	s := strconv.FormatInt(n, 10)
	neg := strings.HasPrefix(s, "-")
	s = strings.TrimPrefix(s, "-")
	var b strings.Builder
	for i, c := range s {
		if i > 0 && (len(s)-i)%3 == 0 {
			b.WriteRune(' ')
		}
		b.WriteRune(c)
	}
	if neg {
		return "-" + b.String()
	}
	return b.String()
}

func (a *App) Routes() http.Handler {
	mux := http.NewServeMux()
	mux.Handle("GET /static/", http.StripPrefix("/static/", http.FileServer(http.Dir("static"))))
	mux.HandleFunc("GET /{$}", a.index)
	mux.HandleFunc("GET /stars/{id}", a.star)
	mux.HandleFunc("GET /carte", a.carte)
	mux.HandleFunc("GET /stats", a.stats)
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		a.fail(w, http.StatusNotFound, "Cette page n'existe pas. Même Introuvable ne l'a pas trouvée.")
	})
	return mux
}

// render exécute le template dans un tampon AVANT d'écrire la réponse :
// une erreur de template donne une vraie page 500, pas une page à moitié écrite.
func (a *App) render(w http.ResponseWriter, status int, page string, data map[string]any) {
	var buf bytes.Buffer
	if err := a.tmpl[page].ExecuteTemplate(&buf, "layout", data); err != nil {
		log.Printf("template %s : %v", page, err)
		http.Error(w, "Erreur interne", http.StatusInternalServerError)
		return
	}
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.WriteHeader(status)
	buf.WriteTo(w)
}

func (a *App) fail(w http.ResponseWriter, status int, msg string) {
	a.render(w, status, "error", map[string]any{"Title": strconv.Itoa(status), "Status": status, "Message": msg})
}

// snapshot récupère les données ; en cas d'échec sans cache, affiche une page 503.
func (a *App) snapshot(w http.ResponseWriter, r *http.Request) (*catalog.Snapshot, bool, bool) {
	ctx, cancel := context.WithTimeout(r.Context(), 8*time.Second)
	defer cancel()
	snap, stale, err := a.store.Get(ctx)
	if err != nil {
		log.Printf("API indisponible : %v", err)
		a.fail(w, http.StatusServiceUnavailable, "L'API Hype Tracker ne répond pas. Vérifiez qu'elle est lancée (docker compose up), puis rechargez la page.")
		return nil, false, false
	}
	if stale {
		log.Printf("API indisponible, données en cache servies")
	}
	return snap, stale, true
}

func (a *App) index(w http.ResponseWriter, r *http.Request) {
	snap, stale, ok := a.snapshot(w, r)
	if !ok {
		return
	}
	q := r.URL.Query()
	debutMin, debutMax := 0, 0
	if value := q.Get("debut_min"); value != "" {
		var err error
		debutMin, err = strconv.Atoi(value)
		if err != nil || debutMin < 0 {
			a.fail(w, http.StatusBadRequest, "La valeur debut_min doit être une année entière.")
			return
		}
	}
	if value := q.Get("debut_max"); value != "" {
		var err error
		debutMax, err = strconv.Atoi(value)
		if err != nil || debutMax < 0 {
			a.fail(w, http.StatusBadRequest, "La valeur debut_max doit être une année entière.")
			return
		}
	}
	if debutMin != 0 && debutMax != 0 && debutMin > debutMax {
		a.fail(w, http.StatusBadRequest, "La borne minimale ne peut pas dépasser la borne maximale.")
		return
	}
	f := catalog.Filter{
		Query: q.Get("q"), Category: q.Get("category"), Country: q.Get("country"),
		DebutMin: debutMin, DebutMax: debutMax,
		UpcomingOnly: q.Get("upcoming") == "1", Solo: q.Get("solo"), Sort: q.Get("sort"),
	}
	a.render(w, 200, "index", map[string]any{
		"Title": "Les stars", "Stale": stale, "F": f, "Stars": snap.Find(f),
		"Total": len(snap.Stars), "Categories": snap.Categories, "Countries": snap.Countries(),
	})
}

func (a *App) star(w http.ResponseWriter, r *http.Request) {
	id, err := strconv.Atoi(r.PathValue("id"))
	if err != nil {
		a.fail(w, http.StatusBadRequest, "L'identifiant doit être un nombre.")
		return
	}
	snap, stale, ok := a.snapshot(w, r)
	if !ok {
		return
	}
	s, found := snap.ByID[id]
	if !found {
		a.fail(w, http.StatusNotFound, "Aucune star avec cet identifiant. Elle a peut-être perdu toute son aura.")
		return
	}
	a.render(w, 200, "star", map[string]any{
		"Title": s.Name, "Stale": stale, "S": s,
		"Tiles": tiles(), "Markers": markers(s.Events), "MapSize": mapSize,
	})
}

func (a *App) carte(w http.ResponseWriter, r *http.Request) {
	snap, stale, ok := a.snapshot(w, r)
	if !ok {
		return
	}
	status := r.URL.Query().Get("status")
	if status == "" {
		status = "upcoming"
	}
	if status == "all" {
		status = ""
	}
	events := snap.AllEvents(status)
	a.render(w, 200, "carte", map[string]any{
		"Title": "Carte des événements", "Stale": stale, "Status": r.URL.Query().Get("status"),
		"Tiles": tiles(), "Markers": markers(events), "MapSize": mapSize, "Count": len(events),
	})
}

func (a *App) stats(w http.ResponseWriter, r *http.Request) {
	snap, stale, ok := a.snapshot(w, r)
	if !ok {
		return
	}
	a.render(w, 200, "stats", map[string]any{
		"Title": "Statistiques", "Stale": stale,
		"ByCountry": barChart(snap.EventsByCountry(10)), "ByStatus": barChart(snap.EventsByStatus()),
	})
}
