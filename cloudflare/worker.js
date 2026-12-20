// Cloudflare Worker that serves the dashboard on your own domain by proxying to its Cloud Run URL.
// (Cloud Run domain mappings are not available in every region; a Google load balancer costs ~$18/month.)
// DNS: proxied A record for your subdomain -> 192.0.2.1 (placeholder; the Worker route answers every request).
// Set the ORIGIN variable on the Worker to the dashboard host, e.g. jobs-digest-dashboard-xxxx.a.run.app.
// Deploy: see README "Deploy your own". Not deployed by GitHub Actions.

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.protocol === "http:") {
      url.protocol = "https:";
      return Response.redirect(url.toString(), 301);
    }
    const host = url.hostname;
    url.hostname = env.ORIGIN;
    const req = new Request(url.toString(), request);
    req.headers.set("X-Forwarded-Host", host);
    const res = await fetch(req, { redirect: "manual" });
    const out = new Response(res.body, res);
    out.headers.set("Strict-Transport-Security", "max-age=31536000");
    return out;
  },
};
