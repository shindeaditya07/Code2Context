"""Indexing errors. Any of these stops the index build: an index is complete or it is not built."""


class IndexingError(Exception):
    """Base class. Never swallowed: a partial index would silently hide code from the agents."""


class EmbeddingError(IndexingError):
    """The embedder returned the wrong number of vectors, the wrong dimension, or a bad value."""


class SourceReadError(IndexingError):
    """A file listed in the snapshot could not be read or decoded as recorded (fail closed)."""
