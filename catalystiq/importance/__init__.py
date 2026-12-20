"""Filing importance: the answer key, the rules baseline and the scorecard for the importance classifier.

How the pieces fit:
  * `sample`  draws a fixed set of NSE filings (read-only from the main database) for a person to label;
  * `labels`  keeps that sample and the person's labels in their own database, data/labels.db;
  * `rules`   is the plain-code baseline: importance from NSE's subject line alone;
  * `score`   compares any set of predictions (rules now, an AI model later) with the labels.

The main database is only ever read. Labels never go into it.
"""
