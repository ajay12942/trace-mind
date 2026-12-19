"""A class with methods, and a standard-library call."""

import math


class Circle:
    def __init__(self, radius: float) -> None:
        self.radius = radius

    @staticmethod
    def square(x: float) -> float:
        return x * x

    def area(self) -> float:
        return math.pi * self.square(self.radius)

    def describe(self) -> str:
        return f"circle r={self.radius} area={self.area():.2f} root={math.sqrt(self.radius):.2f}"
