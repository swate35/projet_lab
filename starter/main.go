package main

import (
	"log"
	"net/http"
	"os"
	"time"

	"hype-app/internal/catalog"
	"hype-app/internal/hype"
	"hype-app/internal/web"
)

func env(key, def string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return def
}

func main() {
	// La configuration vient de l'environnement : jamais de clé en dur dans le code.
	apiURL := env("HYPE_API_URL", "http://localhost:8080/api/v1")
	apiKey := os.Getenv("HYPE_API_KEY")
	if apiKey == "" {
		log.Fatal("HYPE_API_KEY doit être défini")
	}
	addr := env("ADDR", ":3000")

	client := hype.New(apiURL, apiKey, 5*time.Second)
	store := catalog.NewStore(client, 5*time.Minute)

	app, err := web.New(store, "templates")
	if err != nil {
		log.Fatal(err)
	}

	srv := &http.Server{
		Addr:              addr,
		Handler:           app.Routes(),
		ReadHeaderTimeout: 5 * time.Second,
	}
	log.Printf("Hype App sur http://localhost%s (API : %s)", addr, apiURL)
	log.Fatal(srv.ListenAndServe())
}
