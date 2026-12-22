// Publicar apenas os arquivos utilizados pelo navegador.
const fs = require('node:fs');
const files = [
    'index.html', 'login.html', 'dashboard.html', 'style.css', 'dashboard.css',
    'fluxy.css', 'fluxy.svg', 'icons.js', 'dashboard.js', 'goals.js', 'bank.js',
    'card-review.js', 'card-review.css', 'snapshot.html'
];
fs.mkdirSync('dist', { recursive: true });
for (const file of files) fs.copyFileSync(file, 'dist/' + file);
