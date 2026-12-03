export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/ws/")) {
      const origin = (env.API_ORIGIN || "").replace(/\/+$/, "");
      if (!origin) {
        return new Response(JSON.stringify({ error: "API_ORIGIN not configured" }), {
          status: 503,
          headers: { "content-type": "application/json" },
        });
      }
      const targetUrl = `${origin}${url.pathname}${url.search}`;
      return fetch(new Request(targetUrl, request));
    }
    return env.ASSETS.fetch(request);
  },
};
