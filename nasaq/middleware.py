def same_origin(get_response):
    """Let pages talk only to this app, so a library in them cannot report to its maker."""

    def respond(request):
        response = get_response(request)
        response.headers.setdefault(
            "Content-Security-Policy",
            "connect-src 'self' blob: data:; object-src 'none'",
        )
        return response

    return respond
