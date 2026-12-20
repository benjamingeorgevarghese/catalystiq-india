"""Dedup algorithm 1 golden vectors: REAL stored rows (title, raw pubDate, link, description, key).

Do not edit. If a test using these fails, an existing announcement identity would change.
"""
GOLDEN = {'nav_no_link': ['UTI Annual Interval Fund - I',
                 '23-Nov-2026 10:47:00',
                 None,
                 'UTI Asset Management Company Limited has informed the Exchange that the Net '
                 'Asset Value (per unit) of UTI Mutual Fund - UTI FIIF-AIP-1-DPG as on November '
                 '20, 2026 is Rs. 37.3448. |SUBJECT: Declaration of NAV',
                 '1ce557a641b3c712340775e29e32c4a9efcf4e0a30e074ff862b6784c368d066'],
 'results_with_link': ['Divgi Torqtransfer Systems Limited',
                       '23-Nov-2026 10:47:02',
                       'https://nsearchives.nseindia.com/corporate/DIVGITTS_23112026104555_DTTS_Financials_Machinereadable_Q2FY27_HBD_signed.pdf',
                       'Divgi Torqtransfer Systems Limited has informed the Exchange regarding '
                       "'Reattaching herewith the financialresults for quarter ended September 30, "
                       '2026 in Machine Readable Form / Legible copy as per email received from '
                       "NSE'. |SUBJECT: Updates",
                       '772e1dafbc03b2bee2c033dfe2812f09cfe04ce62f5ea51c656e4cf3915da89a'],
 'corp_action_pipes': ['Interarch Building Solutions Limited - Ex-Date: 30-Nov-2026',
                       '23-Nov-2026 10:11:55',
                       'https://www.nseindia.com/companies-listing/corporate-filings-actions',
                       'SERIES:EQ |PURPOSE:FACE VALUE SPLIT (SUB-DIVISION) - FROM RS 10/- PER '
                       'SHARE TO RS 2/- PER SHARE |FACE VALUE:10 |RECORD DATE:30-Nov-2026 |BOOK '
                       'CLOSURE START DATE:- |BOOK CLOSURE END DATE:-',
                       'c7b5e3df57032489c1297887ba8459da3f8c555de7ffb8ca5955aab6156a74bb'],
 'board_meeting': ['SG Mart Limited',
                   '23-Nov-2026 09:51:07',
                   'https://nsearchives.nseindia.com/corporate/xbrl/PRIOR_INTIMATION_26114_WebXMLFile_20261123_095103842.xml',
                   'Board Meeting Intimation |Meeting Date: 26-Nov-2026',
                   'f579adf920dbb1355c8f6c4ef7504354e9cb5f083e1b02b9bc2bb69e9773d454']}
