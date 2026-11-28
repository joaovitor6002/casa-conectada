// Casa Conectada: service worker mínimo (deixa instalar o site como app no celular).
// Não guarda nada em cache: o site sempre fala com o servidor da casa.
self.addEventListener("install", function () { self.skipWaiting(); });
self.addEventListener("activate", function (e) { e.waitUntil(self.clients.claim()); });
self.addEventListener("fetch", function () { /* deixa o navegador buscar normalmente */ });
