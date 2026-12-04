"""Compatibility entry point for bot-owned scraping."""

from .manager_base import load_bot_manager


def scrape(bot):
    return load_bot_manager(bot).dispatch(scrape=True)
