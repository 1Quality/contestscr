from .contestgirl import contestgirl
from .redflagdeals import redflagdeals
from .wordpress import canadianfreestuff, contestcanada

SOURCES = {
    "contestcanada": contestcanada,
    "contestgirl": contestgirl,
    "redflagdeals": redflagdeals,
    "canadianfreestuff": canadianfreestuff,
}

from .us_instant import US_SOURCES

SOURCES.update(US_SOURCES)
