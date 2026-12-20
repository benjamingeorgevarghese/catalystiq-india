"""CatalystIQ IPO module. Phase I1: the IPO watcher.

Isolated from the stock side by design (docs/ipo/watcher_design.md section 3):
  * it has its own database (data/ipo.db), its own migration chain (i0001...), its own
    run lock and its own backup folder;
  * it reads only NSE's official Offer_Documents and Circulars RSS feeds;
  * it never opens or changes the announcement collector's database, and no existing
    package imports it.

It records facts only. It never ranks, recommends or applies for IPOs.
"""
