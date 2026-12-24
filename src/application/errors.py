class NeedsInput(Exception):
    pass


class Uncertain(Exception):
    """An external submission may already have reached its destination."""
