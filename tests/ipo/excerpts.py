"""Short excerpts of real NSE IPO documents' page text, for testing the step-B rules.

Each is a few lines copied character for character (line breaks included) from the text
that pypdf 7.4.1 read from documents NSE published in its IPO RSS feeds, downloaded on
18-Dec-2026 with the owner's approval. They are kept short on purpose: whole documents are
never stored in tests. The rupee sign prints as a backtick in the Milestone Gears notice,
as it does in the PDF's own text.
"""

# Milestone Gears, basis-of-allotment notice (NSE 'advertisement'), PDF page 1
MILESTONE_P1_0 = 'UITY SHARES ON THE MAIN BOARD OF BSE LIMITED'

# Milestone Gears, basis-of-allotment notice, PDF page 1
MILESTONE_P1_1 = 'ges and the trading is expected to commence on Tuesday, December 15, 2026.\nBASIS OF ALLOTMENT\nINITIAL PUBLIC OFFERING OF 43,918,915 EQUITY SHARES OF FACE VALUE OF `2 EACH OF OUR COMPANY (“EQUITY SHARES”) FOR CASH AT A PRICE OF `222.00 PER EQUITY SHARE (INCLUDING A SHARE PREMIUM OF `220.00 PER EQUITY SHARE) (“OFFER PRICE”) AGGREGATING TO `9,750.00 MILLION \n(“OFFER”). THE OFFER COMPRISES A FRESH ISSUE OF 36,036,036 EQUITY SHARES OF FACE VALUE OF `2 EACH AGGREGATING TO `8,000.00 MILLION (“FRESH ISSUE”) AND AN OFFER FOR SALE OF 7,882,879 EQUITY SHARES OF FACE VALUE OF `2 EACH (“OFFERED SHARES”) AGGREGATING TO \n`1,750.00 MILLION, COMPRISING'

# Milestone Gears, basis-of-allotment notice, PDF page 1
MILESTONE_P1_2 = 'UR COMPANY.\nTHE FACE VALUE OF THE EQUITY SHARE IS `2 EACH. THE OFFER '

# Milestone Gears, basis-of-allotment notice, PDF page 1
MILESTONE_P1_3 = 'ITY SHARES.\nANCHOR INVESTOR OFFER PRICE: `222 PER EQUITY \nSHARE OF FACE VALUE OF `2 EACH\nOFFER PRICE: `222 PER EQUITY SHARE OF FACE VAL'

# Milestone Gears, basis-of-allotment notice, PDF page 2
MILESTONE_P2_2 = 'FFER PERIOD\nANCHOR INVESTOR BIDDING DATE OPENED AND CLOSED ON MONDAY, DECEMBER 7, 2026\nBID/OFFER OPENED ON TUESDAY, DECEMBER 8, 2026\nBID/OFFER CLOSED ON THURSDAY, DECEMBER 10, 2026\nAdfactors'

# InCred Holdings, basis-of-allotment notice, PDF page 1
INCRED_P1_1 = 'ges and the trading of the Equity Shares will commence on Wednesday, December 16, 2026.\nBASIS OF ALLOTMENT\nINITIAL PUBLIC OFFERING OF 114,982,504* EQUITY SHARES OF FACE VALUE OF ₹ 10 EACH (“EQUITY SHARES”) OF INCRED HOLDINGS LIMITED (“OUR COMPANY” OR “ISSUER”) FOR CASH AT A PRICE OF \n₹ 130.00 PER EQUITY SHARE (INCLUDING A PREMIUM OF ₹ 120.00 PER EQUITY SHARE) (“OFFER PRICE”) AGGREGATING TO ₹ 14,940.49* MILLION (“OFFER”) COMPRISING A FRESH ISSUE OF 57,747,941* \nEQUITY SHARES AGGREGATING TO ₹ 7,500.00 MILLION BY OUR COMPANY (THE “FRESH ISSUE”) AND AN OFFER FOR SALE OF 57,234,563 EQUITY SHARES (“OFFERED SHARES”) AGGREGATING TO \n₹ 7,440.49 MILLION BY THE SELL'

# InCred Holdings, basis-of-allotment notice, PDF page 2
INCRED_P2_1 = ' PROGRAMME:\nANCHOR INVESTOR BID/OFFER OPENED AND CLOSED ON: TUESDAY, DECEMBER 8, 2026\nBID/OFFER OPENED ON: WEDNESDAY, DECEMBER 9, 2026\nBID/OFFER CLOSED ON: FRIDAY, DECEMBER 11, 2026\nThe Oﬀ er w'

# Veritas Finance, basis-of-allotment notice, PDF page 1
VERITAS_P1_1 = 'es and the \ntrading of the Equity Shares will commence on December 16, 2026.\nBASIS OF ALLOTMENT\nINITIAL PUBLIC OFFERING OF 33,719,991 EQUITY SHARES OF FACE VALUE OF ₹ 10 EACH (“EQUITY SHARES”) OF VERITAS FINANCE LIMITED (“OUR COMPANY” OR “THE COMPANY”) FOR CASH AT A PRICE OF ₹ 351 PER EQUITY \nSHARE (INCLUDING A SHARE PREMIUM OF ₹ 341 PER EQUITY SHARE) (“OFFER PRICE”) AGGREGATING TO ₹ 11,835.72 MILLION COMPRISING A FRESH ISSUE OF 25,641,025 EQUITY SHARES OF FACE VALUE OF ₹ 10 EACH \nAGGREGATING TO ₹ 9,000.00 MILLION BY OUR COMPANY (“FRESH ISSUE”) AND AN OFFER FOR SALE OF 8,078,966 EQUITY SHARES OF FACE VALUE OF ₹10 EACH AGGREGATING TO ₹ 2,835.72 MILLION (“OFFERED S'

# Social Worth Technologies, prospectus, PDF page 1
SOCIAL_WORTH_P1_0 = 'er was made pursuant to Regulation 6(1) of the Securities \nand Exchange Board of India (Issue of Capital and Disclosure \nRequirements) Regulations, 2018, as amended'

# Social Worth Technologies, prospectus, PDF page 2
SOCIAL_WORTH_P2_0 = 'ity Shares. The face \nvalue of each Equity Share is ₹5 each. The Floor '

# Social Worth Technologies, prospectus, PDF page 3
SOCIAL_WORTH_P3_0 = 'E PROMOTER \nINITIAL PUBLIC OFFERING OF 79,263,290*^ EQUITY SHARES OF FACE VALUE OF ₹5 EACH (“EQUITY SHARES”) OF SOCIAL WORTH TECHNOLOGIES LIMITED (“OUR COMPANY” OR “THE COMPANY") FOR \nCASH AT A PRICE OF ₹179 PER EQUITY SHARE (INCLUDING A SHARE PREMIUM OF ₹174 PER EQUITY SHARE) (“OFFER PRICE”) AGGREGATING TO ₹ 14,183.93*^ MILLION (THE “OFFER”) COMPRISING A FRESH \nISSUE OF 41,922,890^* EQUITY SHARES OF FACE VALUE OF ₹5 EACH AGGREGATING TO ₹7,500 MILLION^ BY OUR COMPANY (“FRESH ISSUE”) AND AN OFFER FOR SALE OF 37,340,400* EQUITY SHARES OF \nFACE VALUE OF ₹5 EACH AGGREGATING TO ₹6,683.93 MILLION* BY THE SEL'

# Social Worth Technologies, prospectus, PDF page 10
SOCIAL_WORTH_P10_0 = 't requires \nBid Lot 83 Equity Shares of face value of ₹5 each and in multiples of 83 Equity Shares of face val'

# Social Worth Technologies, prospectus, PDF page 13
SOCIAL_WORTH_P13_1 = '\nPrice Band Price band of a minimum price of ₹170 per Equity Share (i.e., the Floor Price) and the maximum price \nof ₹179 per Equity Share (i.e., the '

# Lalbaba Engineering, prospectus, PDF page 2 (a table: one value spread over lines)
LALBABA_P2_0 = 'FER PERIOD \nANCHOR INVESTOR \nBIDDING DATE \nWednesday, \nDecember 9, \n2026* \nBID/OFFER \nOPENED ON \nThursday, December 10, \n2026 \nBID/OFFER CLOSED \nON \nMonday, December \n14, 2026# \n*The Anch'

# Lalbaba Engineering, prospectus, PDF page 3
LALBABA_P3_0 = 'IT DHANUKA \nINITIAL PUBLIC OFFERING OF 22,914,687* EQUITY SHARES OF FACE VALUE OF ₹ 5 EACH (“EQUITY SHARES”) OF LALBABA ENGINEERING LIMITED (“OUR COMPANY”, “THE COMPANY” OR “ISSUER”) FOR CASH AT A PRICE OF ₹ 422 \nPER EQUITY SHARE (INCLUDING A PREMIUM OF ₹ 417 PER EQUITY SHARE) (“OFFER PRICE”) AGGREGATING TO ₹9,670.00 MILLION* COMPRISING A FRESH ISSUE OF 16,113,744* EQUITY SHARES OF FACE VALUE OF ₹ 5 EACH \nAGGREGATING TO ₹ 6,800.00 MILLION* BY OUR COMPANY (THE “FRESH ISSUE”) AND AN OFFER FOR SALE OF 6,800,943* EQUITY SHARES OF FACE VALUE ₹ 5 EACH AGGREGATING TO ₹2,870.00 MILLION* (THE “OFFE'

# Lalbaba Engineering, prospectus, PDF page 9
LALBABA_P9_0 = 't requires \nBid Lot 35 Equity Shares and in multiples of 35 Equity Shares thereafter '

# Lalbaba Engineering, prospectus, PDF page 12
LALBABA_P12_0 = '\nPrice Band Price band of a minimum price of ₹ 400 per Equity Share (Floor Price) and the \nmaximum price of ₹ 422 per Equity Share (Cap Price)'

# Lalbaba Engineering, prospectus, PDF page 3: one seller's part of the offer for sale
LALBABA_P3_SELLERS = 'COMPRISING AN OFFER FOR SALE OF 2,559,241* EQUITY SHARES OF FACE VALUE ₹ 5 EACH AGGREGATING TO ₹ 1,080.00 MILLION* BY LBIC ENGINEERING PRIVATE LIMITED, 1,800,947* EQUITY SHARES OF FACE VALUE ₹ 5 EACH \nAGGREGATING  TO ₹760.00 MILLION* BY KISHAN DHANUKA'

# Social Worth Technologies, prospectus, PDF page 1
SOCIAL_WORTH_P1_EMPLOYEE_DISCOUNT = '^An Employee Discount of ₹17.00 per Equity Share of face value of ₹5 each was offered to Eligible Employees Bidding in the Employee Reservation Portion.'

# Lalbaba Engineering, prospectus, PDF page 2
LALBABA_P2_FOOTNOTE = '*The Anchor Investor Bidding Date was one Working Day prior to the Bid/Offer Opening Date.'
