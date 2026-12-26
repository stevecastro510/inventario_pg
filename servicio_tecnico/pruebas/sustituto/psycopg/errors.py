class _Diag:
    def __init__(self, m): self.message_primary = m
class Error(Exception):
    def __init__(self, m=""):
        super().__init__(m); self.diag = _Diag(m)
class RaiseException(Error): pass
class UniqueViolation(Error): pass
class CheckViolation(Error): pass
class InsufficientPrivilege(Error): pass
