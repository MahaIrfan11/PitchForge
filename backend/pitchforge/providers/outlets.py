"""Outlet classification.

Coverage in the FT is not the same thing as a syndicated press release on
EIN Presswire. The verdict rule does not currently weight by tier — it just
counts articles — but the tier is recorded on every article so a human reading
a lead can see at a glance whether the "coverage" is real journalism or the
company's own wire distribution.
"""

from __future__ import annotations

from ..models import OutletTier

NATIONAL = {
    "nytimes.com", "washingtonpost.com", "wsj.com", "ft.com", "bbc.co.uk", "bbc.com",
    "theguardian.com", "telegraph.co.uk", "thetimes.co.uk", "independent.co.uk",
    "reuters.com", "bloomberg.com", "cnbc.com", "cnn.com", "forbes.com",
    "economist.com", "apnews.com", "nbcnews.com", "abcnews.go.com", "usatoday.com",
    "businessinsider.com", "fortune.com", "axios.com", "politico.com", "npr.org",
    "aljazeera.com", "dw.com", "lemonde.fr", "spiegel.de", "handelsblatt.com",
    "thenationalnews.com", "gulfnews.com", "khaleejtimes.com", "arabianbusiness.com",
    "scmp.com", "straitstimes.com", "smh.com.au", "theaustralian.com.au",
    "globeandmail.com", "thestar.com", "irishtimes.com", "cityam.com",
    "standard.co.uk", "dailymail.co.uk", "mirror.co.uk", "express.co.uk",
    "inc.com", "fastcompany.com", "wired.com", "theatlantic.com", "vox.com",
    # Added after a live run put these in "unknown".
    "sky.com", "itv.com", "channel4.com", "metro.co.uk", "inews.co.uk",
    "thesun.co.uk", "morningstar.com", "marketwatch.com", "barrons.com",
    "nypost.com", "latimes.com", "chicagotribune.com", "bostonglobe.com",
    "time.com", "newsweek.com", "theconversation.com", "euronews.com",
    "france24.com", "rte.ie", "abc.net.au", "cbc.ca", "nzherald.co.nz",
}

TRADE = {
    "techcrunch.com", "venturebeat.com", "theverge.com", "arstechnica.com",
    "engadget.com", "zdnet.com", "theregister.com", "infoworld.com",
    "computerweekly.com", "itpro.com", "siliconrepublic.com", "sifted.eu",
    "tech.eu", "uktech.news", "eu-startups.com", "techerati.com", "tech.co",
    "crunchbase.com", "pitchbook.com", "finextra.com", "fintechfutures.com",
    "americanbanker.com", "bankingdive.com", "insurancetimes.co.uk",
    "retailweek.com", "grocerygazette.co.uk", "thegrocer.co.uk",
    "constructionnews.co.uk", "building.co.uk", "pharmatimes.com",
    "fiercebiotech.com", "fiercepharma.com", "medcitynews.com", "statnews.com",
    "hrmagazine.co.uk", "peoplemanagement.co.uk", "marketingweek.com",
    "campaignlive.co.uk", "adage.com", "thedrum.com", "prweek.com",
    "supplychaindive.com", "logisticsmanager.com", "energyvoice.com",
    "rechargenews.com", "pv-magazine.com", "greentechmedia.com",
    "hospitalitynet.org", "thecaterer.com", "propertyweek.com", "estateagenttoday.co.uk",
    "law.com", "legalfutures.co.uk", "accountancyage.com", "cityam.co.uk",
    "startups.co.uk", "businesscloud.co.uk", "insidermedia.com", "growthbusiness.co.uk",
    # Added after a live run put these in "unknown" — the fintech trade press
    # is dense and none of it was being tiered.
    "thefintechtimes.com", "fintechmagazine.com", "fintech.global",
    "crowdfundinsider.com", "gfmag.com", "thefinanser.com", "altfi.com",
    "thepaypers.com", "pymnts.com", "bankingtech.com", "electronicpaymentsinternational.com",
    "ffnews.com", "fintechnews.org", "ibsintelligence.com", "financemagnates.com",
    "theblock.co", "coindesk.com", "cointelegraph.com",
    "digitalhealth.net", "healthcareitnews.com", "mobihealthnews.com",
    "chargedretail.co.uk", "internetretailing.net", "essentialretail.com",
    "manufacturingtoday.com", "themanufacturer.com", "packagingnews.co.uk",
    "edie.net", "businessgreen.com", "current-news.co.uk", "solarpowerportal.co.uk",
    "peoplemanagement.co.uk", "hrgrapevine.com", "recruiter.co.uk",
    "legalcheek.com", "thelawyer.com", "cityam.com/law",
    "housingtoday.co.uk", "insidehousing.co.uk", "showhouse.co.uk",
}

# Press-release distribution, not editorial coverage.
WIRE = {
    "prnewswire.com", "businesswire.com", "globenewswire.com", "einpresswire.com",
    "einnews.com", "openpr.com", "prweb.com", "pressat.co.uk", "newswire.com",
    "accesswire.com", "presswire.com", "24-7pressrelease.com", "prlog.org",
    "issuewire.com", "prunderground.com", "webwire.com", "menafn.com",
    "zawya.com", "streetinsider.com", "marketscreener.com", "stocktitan.net",
    "finanznachrichten.de", "pr.com",
}

BLOG_HOSTS = {
    "medium.com", "substack.com", "wordpress.com", "blogspot.com", "ghost.io",
    "dev.to", "hashnode.dev", "tumblr.com", "linkedin.com", "reddit.com",
    "facebook.com", "x.com", "twitter.com", "youtube.com", "quora.com",
    "wikipedia.org",
}

LOCAL_MARKERS = (
    "local", "gazette", "herald", "chronicle", "examiner", "advertiser",
    "echo", "courier", "tribune", "post", "observer", "journal", "argus",
    "citizen", "sentinel", "bulletin", "register", "daily",
)

TIER_RANK: dict[OutletTier, int] = {
    OutletTier.NATIONAL: 5,
    OutletTier.TRADE: 4,
    OutletTier.LOCAL: 3,
    OutletTier.UNKNOWN: 2,
    OutletTier.BLOG: 1,
    OutletTier.WIRE: 0,
}


def _root(domain: str) -> str:
    d = domain.lower().strip()
    return d[4:] if d.startswith("www.") else d


def classify_outlet(domain: str) -> OutletTier:
    d = _root(domain)
    if not d:
        return OutletTier.UNKNOWN

    for exact, tier in (
        (WIRE, OutletTier.WIRE),
        (NATIONAL, OutletTier.NATIONAL),
        (TRADE, OutletTier.TRADE),
        (BLOG_HOSTS, OutletTier.BLOG),
    ):
        if d in exact or any(d.endswith("." + e) for e in exact):
            return tier

    if any(marker in d for marker in LOCAL_MARKERS):
        return OutletTier.LOCAL
    return OutletTier.UNKNOWN


def highest_tier(tiers: list[OutletTier]) -> OutletTier:
    if not tiers:
        return OutletTier.UNKNOWN
    return max(tiers, key=lambda t: TIER_RANK[t])
