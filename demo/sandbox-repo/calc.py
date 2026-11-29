"""Tiny demo project for PR Shepherd's sandbox runs.

Deliberately small: one module, one test file. The Shepherd clones this
repo, runs `python3 -m pytest -q`, and reports the result.
"""


def add(a, b):
    return a + b


def divide(a, b):
    if b == 0:
        raise ValueError("division by zero")
    return a / b
