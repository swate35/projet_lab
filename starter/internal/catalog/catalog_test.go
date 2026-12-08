package catalog

import (
	"context"
	"testing"

	"hype-app/internal/hype"
)

type stubAPI struct {
	stars      []hype.Star
	events     []hype.Event
	venues     []hype.Venue
	categories []hype.Category
}

func (s stubAPI) Stars(context.Context) ([]hype.Star, error) {
	return s.stars, nil
}

func (s stubAPI) Events(context.Context) ([]hype.Event, error) {
	return s.events, nil
}

func (s stubAPI) Venues(context.Context) ([]hype.Venue, error) {
	return s.venues, nil
}

func (s stubAPI) Categories(context.Context) ([]hype.Category, error) {
	return s.categories, nil
}

func TestStoreFetchBuildsSnapshotAndFilters(t *testing.T) {
	api := stubAPI{
		stars: []hype.Star{
			{ID: 1, Name: "Délulu Céline", Category: "influence"},
			{ID: 2, Name: "Groupe", Category: "musique", Members: []string{"Alice"}},
		},
		events: []hype.Event{{ID: 3, StarID: 1, VenueID: 4}},
		venues: []hype.Venue{{ID: 4, Name: "Salle", City: "Paris"}},
		categories: []hype.Category{
			{Slug: "influence", Label: "Influence"},
		},
	}

	snap, stale, err := NewStore(api, 0).Get(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	if stale {
		t.Fatal("un premier chargement ne doit pas être périmé")
	}
	if got := snap.ByID[1].Events; len(got) != 1 || got[0].Venue.City != "Paris" {
		t.Fatalf("relation événement/lieu incorrecte : %+v", got)
	}

	if got := snap.Find(Filter{Query: "celine", Category: "INFLUENCE"}); len(got) != 1 || got[0].ID != 1 {
		t.Errorf("filtre nom/catégorie = %+v, attendu la star 1", got)
	}
	if got := snap.Find(Filter{Query: "alice", Category: "musique"}); len(got) != 1 || got[0].ID != 2 {
		t.Errorf("filtre membre/catégorie = %+v, attendu la star 2", got)
	}
}

func TestCombinedFiltersAndAccents(t *testing.T) {
	snap := build(
		[]hype.Star{
			{ID: 1, Name: "Délulu Céline", Genre: "Pop", DebutYear: 2020, Members: nil, Category: "influence"},
			{ID: 2, Name: "Les Étoiles", Genre: "Rock", DebutYear: 2010, Members: []string{"Alice", "Bob"}, Category: "musique"},
		},
		[]hype.Event{
			{ID: 10, StarID: 1, VenueID: 4, Status: "upcoming"},
			{ID: 11, StarID: 2, VenueID: 5, Status: "past"},
		},
		[]hype.Venue{
			{ID: 4, City: "Montréal", Country: "Canada", CountryCode: "CA"},
			{ID: 5, City: "Paris", Country: "France", CountryCode: "FR"},
		},
		nil,
	)

	tests := []struct {
		name   string
		filter Filter
		want   int
	}{
		{"genre accent insensitive", Filter{Query: "pop"}, 1},
		{"city accent insensitive", Filter{Query: "montreal"}, 1},
		{"debut interval", Filter{DebutMin: 2018, DebutMax: 2022}, 1},
		{"solo", Filter{Solo: "solo"}, 1},
		{"groupe", Filter{Solo: "groupe"}, 1},
		{"upcoming", Filter{UpcomingOnly: true}, 1},
		{"country", Filter{Country: "CA"}, 1},
		{"combined", Filter{Category: "influence", DebutMin: 2020, Solo: "solo", Country: "CA", UpcomingOnly: true}, 1},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			got := snap.Find(tt.filter)
			if len(got) != tt.want {
				t.Errorf("Find(%+v) a retourné %d stars, attendu %d", tt.filter, len(got), tt.want)
			}
		})
	}
}
