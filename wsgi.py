"""Point d'entrée WSGI pour la VM : `gunicorn -w 2 -b 127.0.0.1:8000 wsgi:app`.

À placer derrière un reverse proxy HTTPS (nginx, Caddy) avec TRUSTED_PROXY_COUNT=1.
"""
from server import app, bootstrap

bootstrap()

__all__ = ["app"]
