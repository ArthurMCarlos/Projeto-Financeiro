// Publicar apenas os arquivos utilizados pelo navegador.
const fs = require('node:fs');
const files = [
    'snapshot.html',
    'index.html', 'login.html', 'dashboard.html', 'style.css', 'dashboard.css',
    'fluxy.css', 'fluxy.svg', 'icons.js', 'dashboard.js', 'goals.js', 'bank.js',
    'card-review.js', 'card-review.css', 'hybrid.js', 'hybrid.css'
];
fs.mkdirSync('dist', { recursive: true });
for (const file of files) fs.copyFileSync(file, 'dist/' + file);
