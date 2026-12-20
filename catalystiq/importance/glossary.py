"""Plain meanings of terms that appear in NSE announcements, for the Label filings page.

Written from NSE's general list of announcement types and common market words, without looking at any sampled
filing. Meanings only: an entry says what an event is, never how much it matters (that is the labeller's call,
with the guide). A test keeps importance words out, so the glossary cannot become another copy of the rules.
"""
from __future__ import annotations

GLOSSARY_VERSION = "glossary-v1"

GLOSSARY: tuple[tuple[str, str], ...] = (
    ("Acquisition", "The company buys shares in, or the business of, another company: all of it or a part."),
    ("Action(s) taken or orders passed", "A regulator, tax authority or court has acted on, or issued an order "
                                         "about, the company."),
    ("AGM, EGM, postal ballot", "Ways shareholders vote on company decisions: the yearly general meeting, a special "
                                "(extraordinary) meeting, or a vote by post or online."),
    ("Allotment of securities", "The company has issued new shares, debentures or other securities to the people "
                                "who subscribed for them."),
    ("Amalgamation, merger", "Two or more companies combine into one."),
    ("Analyst or investor meet", "The company's managers meet analysts or investors; the filing usually gives the "
                                 "date and who attends."),
    ("Auditor (statutory)", "The outside accounting firm that checks the company's accounts each year."),
    ("Board meeting intimation", "Advance notice that the board of directors will meet on a date, with the topics "
                                 "it will consider."),
    ("Bonus issue", "Free extra shares given to existing shareholders in a fixed ratio, such as 1 for every 2 held."),
    ("Buyback", "The company buys its own shares back from shareholders."),
    ("Capacity addition", "The company can now produce more than before, for example with a new production line."),
    ("Clarification sought by the exchange", "NSE has asked the company to explain something, such as its results, "
                                             "a news report or a gap in a filing."),
    ("Commencement of operations", "A new plant, unit or business has started working commercially."),
    ("Convertible warrants", "Rights that let the holder get shares later at a price fixed today."),
    ("Credit rating", "An agency's opinion of how likely the company is to repay its debts. It can be upgraded, "
                      "downgraded or reaffirmed (left unchanged)."),
    ("Default", "The company did not pay interest or repay a loan or bond on time."),
    ("Demerger", "A company separates one of its businesses into a different company."),
    ("Directors, KMP, SMP", "Board members, key managerial personnel (such as the CEO, CFO and company secretary) "
                            "and senior management. A change means someone joined or left."),
    ("Disinvestment", "The company sells all or part of its stake in another company or business."),
    ("Dividend", "A part of the company's profit paid out to shareholders, per share."),
    ("Financial results", "The company's revenue, profit and accounts for a quarter or a year."),
    ("Fund raising", "Getting money from investors or lenders: by issuing shares or bonds, or by borrowing."),
    ("Insolvency (IBC, CIRP)", "A legal process that starts when a company cannot pay its debts; an appointed "
                               "professional may take charge of the company."),
    ("Insider trading (PIT) forms, trading plan", "Forms filed when directors, employees or other insiders trade, "
                                                  "or plan to trade, the company's shares."),
    ("Litigation pending", "A lawsuit or dispute involving the company is still going on."),
    ("Newspaper publication", "A copy of a notice the company printed in newspapers because the rules require it."),
    ("Non-convertible debentures (NCDs)", "Bonds: money borrowed from investors, paid back with interest. They never "
                                          "turn into shares."),
    ("Orders or contracts (bagging, receiving, awarding)", "A customer has given the company work to do or goods "
                                                           "to supply."),
    ("Outcome of board meeting", "What the board of directors decided at its meeting."),
    ("Pledge", "Shares given as security for a loan, often by the company's promoters."),
    ("Preferential issue", "New shares or warrants sold to chosen investors rather than to everyone; it brings in "
                           "money."),
    ("Press release", "The company's own announcement to the media; its title usually says what it is about."),
    ("Price movement, spurt in volume", "NSE saw unusual trading in the share and wrote to the company to ask "
                                        "whether there is news behind it."),
    ("Promoter", "The founders or controlling owners of a company."),
    ("Qualified institutional placement (QIP)", "New shares sold to large institutional investors to raise money."),
    ("Record date", "The cut-off date: whoever holds the shares on this date gets the dividend, bonus or other "
                    "benefit."),
    ("Regulation 30", "SEBI's rule that a listed company must tell the exchange about certain events. A filing that "
                      "only names the rule does not say which event it is."),
    ("Related party transactions", "Dealings with people or companies linked to the company or its owners, such "
                                   "as group companies."),
    ("Rights issue", "Existing shareholders are offered new shares, often below the market price, to raise money."),
    ("Scheme of arrangement", "A restructuring plan approved by a tribunal, such as a merger, a demerger or a change "
                              "to the company's capital."),
    ("Security cover certificate", "A certificate that the assets pledged for the company's bonds are enough to "
                                   "cover them."),
    ("Slump sale", "A business unit is sold as a whole, for one lump-sum price."),
    ("Stock split", "Each share is divided into more shares of a smaller face value; the total value held does not "
                    "change."),
    ("Trading window", "A period, usually before results, when insiders may not trade the company's shares."),
)
