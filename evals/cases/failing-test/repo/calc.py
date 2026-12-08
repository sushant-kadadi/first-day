def add(a: int, b: int) -> int:
    return a + b + 1


def divide(a: float, b: float) -> float:
    if b == 0:
        raise ZeroDivisionError("b must be non-zero")
    return a / b
