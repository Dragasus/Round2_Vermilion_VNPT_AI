"""Evidence: what a paper or a conversation adds to what the bank already knows.

AI reads (VNPT SmartReader, SmartVoice, SmartBot) -> a PROPOSED fact -> the RM confirms -> the engine recomputes.
A proposed fact never touches a figure. A confirmed one is applied to a copy of the customer's tables (apply.py), so the
stored data never changes and removing the fact restores the earlier result exactly.
"""
from .apply import data_level, view
from .ask import needs_orders, wanted
from .facts import KINDS, clean

__all__ = ["KINDS", "clean", "data_level", "needs_orders", "view", "wanted"]
