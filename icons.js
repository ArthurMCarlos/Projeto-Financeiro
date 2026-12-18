const fluxIcon = (() => {
    const paths = {
        "shirt": "M8 3a4 4 0 0 0 8 0l6 3-2 5-3-1v11H7V10l-3 1-2-5z",
        "grid": "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
        "food": "M4 3v7q3 3 6 0V3 M7 3v18 M19 21V3q-5 3-5 11h5",
        "cart": "M2 3h3l3 12h11l3-9H6 M10 20a1 1 0 1 1-2 0 1 1 0 1 1 2 0 M20 20a1 1 0 1 1-2 0 1 1 0 1 1 2 0",
        "car": "M3 17v-6l3-6h12l3 6v6H3z M3 11h18 M6 14h1m10 0h1 M5 17v2m14-2v2",
        "bill": "M5 3h14v18l-4-2-3 2-3-2-4 2z M9 8h6m-6 4h5",
        "home": "M2 11l10-9 10 9 M5 9v12h5v-7h4v7h5V9",
        "health": "M9 3h6v6h6v6h-6v6H9v-6H3V9h6z",
        "book": "M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14",
        "play": "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0 M10 8l6 4-6 4z",
        "trend": "M3 18l7-7 4 4 7-9 M15 6h6v6",
        "tag": "M3 3h9l10 10-9 9L3 12z M8 7a1 1 0 1 0 0 2 1 1 0 1 0 0-2",
        "work": "M3 7h18v13H3z M9 7V4h6v3 M3 11q9 4 18 0 M12 12v3",
        "income": "M18 6 6 18M6 7v11h11",
        "expense": "M6 18 18 6M7 6h11v11",
        "card": "M3 5h18v14H3z M3 10h18 M6 15h3",
        "calendar": "M4 5h16v16H4z M4 10h16 M8 3v4m8-4v4",
        "check": "M4 12l5 5L20 6",
        "error": "M6 6l12 12M6 18 18 6",
        "warn": "M12 3 2 21h20z M12 10v4m0 3v.2",
        "info": "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0 M12 11v5m0-9v.2",
        "goal": "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0",
        "sun": "M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0 M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1",
        "moon": "M21 13A9 9 0 0 1 11 3a9 9 0 1 0 10 10Z",
        "menu": "M4 6h16M4 12h16M4 18h16",
        "undo": "M9 4 3 10l6 6M3 10h11q7 0 7 9"
    };
    return function fluxIcon(name) {
    return '<svg aria-hidden="true" class="flux-icon" width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="' + paths[name] + '"/></svg>';
};
})();
