"""Fallback prompt bank used when Neuro doesn't author a prompt in time."""

from __future__ import annotations

import random

PROMPT_BANK: list[str] = [
    "The worst possible name for a new perfume",
    "An honest tagline for the dating app of your nightmares",
    "Something a villain would say to seem relatable",
    "The most cursed Twitch chat command",
    "A motivational poster you'd find in hell's break room",
    "The real reason your package is delayed",
    "A surprising hobby of your accountant",
    "Why you should never let an AI host a game show",
    "The headline that ended civilization",
    "A new feature in next year's iPhone that nobody asked for",
    "What your dog would tweet if it had thumbs",
    "The worst superpower for a superhero to have",
    "An olympic event for the chronically lazy",
    "A confession your smart fridge would make",
    "The B-side of the cereal aisle",
    "What aliens would ask first upon landing",
    "The least appealing flavor for toothpaste",
    "A bedtime story for capitalists",
    "An unhelpful tip from your GPS",
    "The actual reason humans dream",
]


def random_prompt() -> str:
    return random.choice(PROMPT_BANK)
