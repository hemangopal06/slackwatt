"""Downloads from the two public sources."""


class SourceError(RuntimeError):
    """A public source did not deliver what we need. Trying again later may help."""
