"""Compress authorized replenishment responses without caching user data."""
import gzip

from flask import request


def compress_replenishment_response(response):
    # Downloads and streaming responses must retain their original transport.
    if (response.status_code != 200 or request.method == "HEAD"
            or response.is_streamed or response.direct_passthrough
            or response.mimetype not in {"application/json", "text/html"}
            or response.headers.get("Content-Encoding")
            or "no-transform" in response.cache_control):
        return response
    content = response.get_data()
    if len(content) < 2048:
        return response
    response.vary.add("Accept-Encoding")
    if request.accept_encodings["gzip"] <= 0:
        return response
    compressed = gzip.compress(content, compresslevel=4, mtime=0)
    if len(compressed) >= len(content):
        return response
    response.set_data(compressed)
    response.headers["Content-Encoding"] = "gzip"
    # A strong validator for the original bytes would no longer be valid.
    if response.get_etag()[0]:
        response.set_etag(response.get_etag()[0], weak=True)
    return response
