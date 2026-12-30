"""Template context shared by all pages."""


def published(request):
    """True when the page is rendered for the public site, which has no admin and
    links to the municipalities' PDFs instead of the preserved copies."""
    return {"published": getattr(request, "published", False)}
