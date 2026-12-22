"""Alerts for what you own: falls in your funds (ETFs), and new NSE filings by your companies.

    python3 -m catalystiq.alerts check

It reads two things and changes neither: your list in data/holdings.csv and the main database (opened read-only).
Its own memory, data/alerts.db, makes sure each alert is sent once. It states facts and never says buy, sell or hold.
"""
