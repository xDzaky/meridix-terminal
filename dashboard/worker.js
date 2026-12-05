export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/ws/")) {
      const origin = (env.API_ORIGIN || "https://31-58-103-59.sslip.io").replace(/\/+$/, "");
      if (!origin) {
        return new Response(JSON.stringify({ error: "API_ORIGIN not configured" }), {
          status: 503,
          headers: { "content-type": "application/json" },
        });
      }
      const targetUrl = `${origin}${url.pathname}${url.search}`;
      return fetch(new Request(targetUrl, request));
    }
    if (url.pathname === "/" || url.pathname === "") {
      return env.ASSETS.fetch(new Request(new URL("/landing.html", request.url), request));
    }
    if (url.pathname === "/app" || url.pathname.startsWith("/app/") || url.pathname === "/dashboard") {
      return env.ASSETS.fetch(new Request(new URL("/index.html", request.url), request));
    }
    return env.ASSETS.fetch(request);
  },
};
