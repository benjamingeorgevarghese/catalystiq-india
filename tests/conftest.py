import pytest
from catalystiq.database import AnnouncementRepository, connect

SAMPLE_RSS = """<rss version="2.0"><channel>
<lastBuildDate>Mon, 23 Nov 2026 10:49:42 +0530</lastBuildDate>
<item><title>Divgi Torqtransfer Systems Limited</title>
<link>https://nsearchives.nseindia.com/corporate/DIVGITTS.pdf</link>
<description>Divgi has informed the Exchange regarding results. |SUBJECT: Updates</description>
<pubDate>23-Nov-2026 10:47:02</pubDate></item>
<item><title>UTI Annual Interval Fund - I</title><link/>
<description>NAV is Rs. 37.3448. |SUBJECT: Declaration of NAV</description>
<pubDate>23-Nov-2026 10:47:00</pubDate></item>
<item><title>SG Mart Limited</title><link>https://x/y.xml</link>
<description>Board Meeting Intimation |Meeting Date: 26-Nov-2026</description>
<pubDate>not a date</pubDate></item>
<item><title/><description/><pubDate>23-Nov-2026 10:00:00</pubDate></item>
</channel></rss>"""


@pytest.fixture
def repo():
    return AnnouncementRepository(connect(":memory:"))
