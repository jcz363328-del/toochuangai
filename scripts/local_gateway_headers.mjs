// The gateway and Flask both bind to loopback. Preserve a direct local request
// as local; forwarded/tunnel traffic must retain its proxy markers so Flask's
// local-superadmin guard can reject it.
export function upstreamHeaders(request, targetPort) {
  const headers = { ...request.headers };
  const host = String(headers.host || "");
  const loopbackHost = /^(?:localhost|127\.0\.0\.1)(?::\d+)?$/i.test(host);
  const loopbackPeer = ["127.0.0.1", "::1"].includes(request.socket.remoteAddress);
  const forwarded = ["forwarded", "x-forwarded-for", "x-forwarded-host", "x-real-ip"]
    .some(name => Object.hasOwn(headers, name));
  if (targetPort === 8100 && loopbackHost && loopbackPeer && !forwarded) {
    return headers;
  }
  return {
    ...headers,
    "x-forwarded-host": headers["x-forwarded-host"] || host || "localhost:8000",
    "x-forwarded-proto": headers["x-forwarded-proto"] || "http",
    "x-forwarded-for": headers["x-forwarded-for"] || request.socket.remoteAddress,
  };
}
