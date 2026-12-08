export async function onRequest({ request, env }) {
  if (!env.MAILI_API_ORIGIN) {
    return new Response("MAILI API origin is not configured", { status: 503 });
  }

  let upstreamOrigin;
  try {
    upstreamOrigin = new URL(env.MAILI_API_ORIGIN);
  } catch {
    return new Response("MAILI API origin is invalid", { status: 500 });
  }

  if (upstreamOrigin.protocol !== "https:") {
    return new Response("MAILI API origin must use HTTPS", { status: 500 });
  }

  const target = new URL(request.url);
  target.protocol = upstreamOrigin.protocol;
  target.host = upstreamOrigin.host;
  target.username = upstreamOrigin.username;
  target.password = upstreamOrigin.password;

  const headers = new Headers(request.headers);
  headers.delete("host");
  const init = { method: request.method, headers, redirect: "manual" };
  if (request.method !== "GET" && request.method !== "HEAD") {
    init.body = request.body;
  }

  return fetch(new Request(target.toString(), init));
}
