import assert from "node:assert/strict";
import { test } from "node:test";
import { upstreamHeaders } from "../scripts/local_gateway_headers.mjs";

const request = (headers = {}, remoteAddress = "127.0.0.1") => ({
  headers: { host: "127.0.0.1:8000", ...headers }, socket: { remoteAddress },
});

test("direct loopback main-app requests preserve local identity eligibility", () => {
  for (const host of ["127.0.0.1:8000", "localhost:8000", "localhost", "LOCALHOST:8000"]) {
    const input = request({ host, cookie: "session=fixture" });
    assert.deepEqual(upstreamHeaders(input, 8100), input.headers);
  }
});

test("external hosts, peers and incoming proxy markers stay ineligible", () => {
  const inputs = [
    request({ host: "localhost.attacker.com" }),
    request({ host: "public.example.com" }),
    request({}, "192.168.1.2"),
    ...["forwarded", "x-forwarded-for", "x-forwarded-host", "x-real-ip"].map(name => request({ [name]: "external" })),
    request({ "x-forwarded-for": "" }),
  ];
  for (const input of inputs) {
    const result = upstreamHeaders(input, 8100);
    assert.ok(result["x-forwarded-for"]);
    assert.ok(result["x-forwarded-host"]);
    for (const name of ["forwarded", "x-forwarded-for", "x-forwarded-host", "x-real-ip"]) {
      if (input.headers[name]) assert.equal(result[name], input.headers[name]);
    }
  }
});

test("other local services retain proxy headers", () => {
  for (const port of [8501, 8502]) {
    const result = upstreamHeaders(request(), port);
    assert.equal(result["x-forwarded-for"], "127.0.0.1");
    assert.equal(result["x-forwarded-host"], "127.0.0.1:8000");
  }
});
