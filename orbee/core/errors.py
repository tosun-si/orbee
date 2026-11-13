class OrbeeError(Exception):
    """Base class for every failure the user can act on."""


class InvalidScopeError(OrbeeError):
    pass


class InvalidChangeEventError(OrbeeError):
    pass


class SourceUnavailableError(OrbeeError):
    """A source could not be read. Its data is unknown: never report it as empty or healthy."""


class ConfigurationError(OrbeeError):
    pass


class InvalidFailureError(OrbeeError):
    pass


class InvalidWindowError(OrbeeError):
    pass
