module.exports = {
    darkMode: ['class', '[data-theme="dark"]'],
    content: ['./index.html', './app.js'],
    theme: {
        extend: {
            // Toutes les couleurs viennent de variables CSS (styles.css) : thème clair/sombre.
            colors: {
                base: 'var(--bg)',
                surface: 'var(--surface)',
                surface2: 'var(--surface2)',
                inset: 'var(--inset)',
                line: 'var(--line)',
                fg: 'var(--fg)',
                fg2: 'var(--fg2)',
                muted: 'var(--muted)',
                faint: 'var(--faint)',
                up: 'var(--up)',
                down: 'var(--down)',
                accent: 'var(--accent)',
                onaccent: 'var(--onaccent)',
                blue: 'var(--blue)',
                purple: 'var(--purple)'
            }
        }
    }
};
