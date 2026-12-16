"""Curated, categorized tag bank for Zero-Clutter Auto-Tagging (DupFinder Pro v8.7.0).

Design principles:
- Objective, singularized nouns & lighting/activity concepts across 4 strict categories.
- No subjective adjectives ("beautiful", "nice"), no camera/ISO specs, no plural duplicates,
  and no hyper-specific breeds/species/landmarks that trigger CLIP hallucinations.
- Per-category caps (`CATEGORY_CAPS`) keep tags focused and clutter-free.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Optional


CATEGORY_CAPS: dict[str, int] = {
    "scene": 2,
    "subject": 2,
    "light": 1,
    "activity": 1,
}

VALID_CATEGORIES: tuple[str, ...] = ("scene", "subject", "light", "activity")


@dataclass(frozen=True)
class TagEntry:
    """Single curated tag entry with EN/DE labels and CLIP prompt term."""

    slug: str
    category: str
    en: str
    de: str
    prompt_term: str = ""

    @property
    def clip_term(self) -> str:
        return self.prompt_term or self.slug.replace("-", " ")


def _build_entries(
    category: str,
    raw_items: tuple[tuple[str, str, str] | tuple[str, str, str, str], ...],
) -> tuple[TagEntry, ...]:
    out: list[TagEntry] = []
    for item in raw_items:
        if len(item) == 4:
            slug, en, de, prompt_term = item
        else:
            slug, en, de = item
            prompt_term = ""
        out.append(TagEntry(slug=slug, category=category, en=en, de=de, prompt_term=prompt_term))
    return tuple(out)


_SCENE_RAW: tuple[tuple[str, str, str] | tuple[str, str, str, str], ...] = (
    ("mountain", "Mountain", "Berg"),
    ("beach", "Beach", "Strand"),
    ("forest", "Forest", "Wald"),
    ("lake", "Lake", "See"),
    ("river", "River", "Fluss"),
    ("city", "City", "Stadt"),
    ("street", "Street", "Straße"),
    ("indoors", "Indoors", "Innenraum"),
    ("architecture", "Architecture", "Architektur"),
    ("park", "Park", "Park"),
    ("snow", "Snow", "Schnee"),
    ("desert", "Desert", "Wüste"),
    ("field", "Field", "Feld"),
    ("coast", "Coast", "Küste"),
    ("ocean", "Ocean", "Ozean"),
    ("waterfall", "Waterfall", "Wasserfall"),
    ("valley", "Valley", "Tal"),
    ("cliff", "Cliff", "Klippe"),
    ("meadow", "Meadow", "Wiese"),
    ("garden", "Garden", "Garten"),
    ("harbor", "Harbor", "Hafen"),
    ("village", "Village", "Dorf"),
    ("alley", "Alley", "Gasse"),
    ("plaza", "Plaza", "Platz"),
    ("market", "Market", "Markt"),
    ("museum", "Museum", "Museum"),
    ("church", "Church", "Kirche"),
    ("castle", "Castle", "Burg"),
    ("ruin", "Ruin", "Ruine"),
    ("stadium", "Stadium", "Stadion"),
    ("station", "Station", "Bahnhof"),
    ("airport", "Airport", "Flughafen"),
    ("office", "Office", "Büro"),
    ("kitchen", "Kitchen", "Küche"),
    ("cafe", "Cafe", "Café"),
    ("restaurant", "Restaurant", "Restaurant"),
    ("library", "Library", "Bibliothek"),
    ("studio", "Studio", "Studio"),
    ("stage", "Stage", "Bühne"),
    ("farm", "Farm", "Bauernhof"),
    ("vineyard", "Vineyard", "Weinberg"),
    ("glacier", "Glacier", "Gletscher"),
    ("canyon", "Canyon", "Schlucht"),
    ("island", "Island", "Insel"),
    ("pier", "Pier", "Steg"),
    ("lighthouse", "Lighthouse", "Leuchtturm"),
    ("trail", "Trail", "Wanderweg"),
    ("highway", "Highway", "Autobahn"),
    ("tunnel", "Tunnel", "Tunnel"),
    ("rooftop", "Rooftop", "Dachterrasse"),
    ("balcony", "Balcony", "Balkon"),
    ("courtyard", "Courtyard", "Innenhof"),
    ("greenhouse", "Greenhouse", "Gewächshaus"),
    ("botanical-garden", "Botanical Garden", "Botanischer Garten"),
    ("zoo", "Zoo", "Zoo"),
    ("aquarium", "Aquarium", "Aquarium"),
    ("amusement-park", "Amusement Park", "Freizeitpark"),
    ("cemetery", "Cemetery", "Friedhof"),
    ("monument", "Monument", "Denkmal"),
    ("fountain", "Fountain", "Brunnen"),
    ("pool", "Pool", "Schwimmbad"),
    ("spa", "Spa", "Spa"),
    ("gym", "Gym", "Fitnessstudio"),
    ("classroom", "Classroom", "Klassenzimmer"),
    ("workshop", "Workshop", "Werkstatt"),
    ("warehouse", "Warehouse", "Lagerhalle"),
    ("factory", "Factory", "Fabrik"),
    ("construction-site", "Construction Site", "Baustelle"),
    ("dock", "Dock", "Dock"),
    ("marina", "Marina", "Yachthafen"),
    ("boardwalk", "Boardwalk", "Promenadensteg"),
    ("promenade", "Promenade", "Promenade"),
    ("dune", "Dune", "Düne"),
    ("oasis", "Oasis", "Oase"),
    ("tundra", "Tundra", "Tundra"),
    ("savanna", "Savanna", "Savanne"),
    ("wetland", "Wetland", "Feuchtgebiet"),
    ("swamp", "Swamp", "Sumpf"),
    ("pond", "Pond", "Teich"),
    ("stream", "Stream", "Bachlauf"),
    ("brook", "Brook", "Bach"),
    ("lagoon", "Lagoon", "Lagune"),
    ("fjord", "Fjord", "Fjord"),
    ("reef", "Reef", "Riff"),
    ("cave", "Cave", "Höhle"),
    ("volcano", "Volcano", "Vulkan"),
    ("ridge", "Ridge", "Grat"),
    ("summit", "Summit", "Gipfel"),
    ("hill", "Hill", "Hügel"),
    ("orchard", "Orchard", "Obstgarten"),
    ("pasture", "Pasture", "Weide"),
    ("clearing", "Clearing", "Lichtung"),
    ("woods", "Woods", "Gehölz"),
    ("jungle", "Jungle", "Dschungel"),
    ("rainforest", "Rainforest", "Regenwald"),
    ("bamboo-forest", "Bamboo Forest", "Bambuswald"),
    ("autumn-forest", "Autumn Forest", "Herbstwald"),
    ("winter-landscape", "Winter Landscape", "Winterlandschaft"),
    ("urban-skyline", "Urban Skyline", "Skyline"),
    ("suburb", "Suburb", "Vorort"),
    ("residential-street", "Residential Street", "Wohnstraße"),
    ("pedestrian-zone", "Pedestrian Zone", "Fußgängerzone"),
    ("crosswalk", "Crosswalk", "Zebrastreifen"),
    ("sidewalk", "Sidewalk", "Gehweg"),
    ("parking-lot", "Parking Lot", "Parkplatz"),
    ("gas-station", "Gas Station", "Tankstelle"),
    ("train-platform", "Train Platform", "Bahnsteig"),
    ("subway", "Subway", "U-Bahn"),
    ("hallway", "Hallway", "Flur"),
    ("staircase", "Staircase", "Treppenhaus"),
    ("lobby", "Lobby", "Lobby"),
)

_SUBJECT_RAW: tuple[tuple[str, str, str] | tuple[str, str, str, str], ...] = (
    ("dog", "Dog", "Hund"),
    ("cat", "Cat", "Katze"),
    ("bird", "Bird", "Vogel"),
    ("horse", "Horse", "Pferd"),
    ("cow", "Cow", "Kuh"),
    ("sheep", "Sheep", "Schaf"),
    ("deer", "Deer", "Hirsch"),
    ("fox", "Fox", "Fuchs"),
    ("squirrel", "Squirrel", "Eichhörnchen"),
    ("duck", "Duck", "Ente"),
    ("swan", "Swan", "Schwan"),
    ("butterfly", "Butterfly", "Schmetterling"),
    ("bee", "Bee", "Biene"),
    ("fish", "Fish", "Fisch"),
    ("wildlife", "Wildlife", "Wildtier"),
    ("flower", "Flower", "Blume"),
    ("rose", "Rose", "Rose"),
    ("sunflower", "Sunflower", "Sonnenblume"),
    ("tulip", "Tulip", "Tulpe"),
    ("tree", "Tree", "Baum"),
    ("leaf", "Leaf", "Blatt"),
    ("mushroom", "Mushroom", "Pilz"),
    ("cactus", "Cactus", "Kaktus"),
    ("fern", "Fern", "Farn"),
    ("moss", "Moss", "Moos"),
    ("plant", "Plant", "Pflanze"),
    ("car", "Car", "Auto"),
    ("motorcycle", "Motorcycle", "Motorrad"),
    ("bicycle", "Bicycle", "Fahrrad"),
    ("bus", "Bus", "Bus"),
    ("truck", "Truck", "LKW"),
    ("train", "Train", "Zug"),
    ("tram", "Tram", "Straßenbahn"),
    ("airplane", "Airplane", "Flugzeug"),
    ("helicopter", "Helicopter", "Hubschrauber"),
    ("boat", "Boat", "Boot"),
    ("sailboat", "Sailboat", "Segelboot"),
    ("ship", "Ship", "Schiff"),
    ("kayak", "Kayak", "Kajak"),
    ("canoe", "Canoe", "Kanu"),
    ("food", "Food", "Essen"),
    ("coffee", "Coffee", "Kaffee"),
    ("tea", "Tea", "Tee"),
    ("wine", "Wine", "Wein"),
    ("beer", "Beer", "Bier"),
    ("cake", "Cake", "Kuchen"),
    ("bread", "Bread", "Brot"),
    ("fruit", "Fruit", "Obst"),
    ("pizza", "Pizza", "Pizza"),
    ("pasta", "Pasta", "Pasta"),
    ("salad", "Salad", "Salat"),
    ("soup", "Soup", "Suppe"),
    ("dessert", "Dessert", "Dessert"),
    ("ice-cream", "Ice Cream", "Eiscreme"),
    ("breakfast", "Breakfast", "Frühstück"),
    ("dinner", "Dinner", "Abendessen"),
    ("building", "Building", "Gebäude"),
    ("house", "House", "Haus"),
    ("cabin", "Cabin", "Hütte"),
    ("barn", "Barn", "Scheune"),
    ("tower", "Tower", "Turm"),
    ("skyscraper", "Skyscraper", "Wolkenkratzer"),
    ("bridge", "Bridge", "Brücke"),
    ("arch", "Arch", "Bogen"),
    ("dome", "Dome", "Kuppel"),
    ("window", "Window", "Fenster"),
    ("door", "Door", "Tür"),
    ("gate", "Gate", "Tor"),
    ("fence", "Fence", "Zaun"),
    ("bench", "Bench", "Bank"),
    ("lamp", "Lamp", "Lampe"),
    ("lantern", "Lantern", "Laterne"),
    ("sign", "Sign", "Schild"),
    ("clock", "Clock", "Uhr"),
    ("statue", "Statue", "Statue"),
    ("sculpture", "Sculpture", "Skulptur"),
    ("painting", "Painting", "Gemälde"),
    ("mural", "Mural", "Wandgemälde"),
    ("graffiti", "Graffiti", "Graffiti"),
    ("book", "Book", "Buch"),
    ("newspaper", "Newspaper", "Zeitung"),
    ("guitar", "Guitar", "Gitarre"),
    ("piano", "Piano", "Klavier"),
    ("violin", "Violin", "Geige"),
    ("drum", "Drum", "Trommel"),
    ("camera", "Camera", "Kamera"),
    ("laptop", "Laptop", "Laptop"),
    ("phone", "Phone", "Telefon"),
    ("watch", "Watch", "Armbanduhr"),
    ("glasses", "Glasses", "Brille"),
    ("hat", "Hat", "Hut"),
    ("shoe", "Shoe", "Schuh"),
    ("umbrella", "Umbrella", "Regenschirm"),
    ("backpack", "Backpack", "Rucksack"),
    ("suitcase", "Suitcase", "Koffer"),
    ("tent", "Tent", "Zelt"),
    ("campfire", "Campfire", "Lagerfeuer"),
    ("candle", "Candle", "Kerze"),
    ("fireworks", "Fireworks", "Feuerwerk"),
    ("balloon", "Balloon", "Ballon"),
    ("kite", "Kite", "Drachen"),
    ("flag", "Flag", "Flagge"),
    ("mirror", "Mirror", "Spiegel"),
    ("chair", "Chair", "Stuhl"),
    ("table", "Table", "Tisch"),
    ("bed", "Bed", "Bett"),
    ("sofa", "Sofa", "Sofa"),
    ("rug", "Rug", "Teppich"),
    ("vase", "Vase", "Vase"),
    ("pottery", "Pottery", "Keramik"),
    ("jewelry", "Jewelry", "Schmuck"),
    ("ring", "Ring", "Ring"),
    ("bouquet", "Bouquet", "Blumenstrauß"),
    ("present", "Present", "Geschenk"),
    ("toy", "Toy", "Spielzeug"),
    ("doll", "Doll", "Puppe"),
    ("chess", "Chess", "Schach"),
    ("dice", "Dice", "Würfel"),
    ("ball", "Ball", "Ball"),
    ("surfboard", "Surfboard", "Surfbrett"),
    ("ski", "Ski", "Ski"),
    ("snowboard", "Snowboard", "Snowboard"),
    ("skateboard", "Skateboard", "Skateboard"),
    ("wheel", "Wheel", "Rad"),
    ("anchor", "Anchor", "Anker"),
    ("compass", "Compass", "Kompass"),
    ("map", "Map", "Karte"),
    ("globe", "Globe", "Globus"),
    ("telescope", "Telescope", "Teleskop"),
    ("microscope", "Microscope", "Mikroskop"),
    ("tool", "Tool", "Werkzeug"),
    ("hammer", "Hammer", "Hammer"),
    ("key", "Key", "Schlüssel"),
    ("lock", "Lock", "Schloss"),
    ("chain", "Chain", "Kette"),
    ("rope", "Rope", "Seil"),
    ("barrel", "Barrel", "Fass"),
    ("crate", "Crate", "Kiste"),
    ("basket", "Basket", "Korb"),
    ("bottle", "Bottle", "Flasche"),
    ("cup", "Cup", "Tasse"),
    ("mug", "Mug", "Becher"),
    ("plate", "Plate", "Teller"),
    ("bowl", "Bowl", "Schüssel"),
    ("fork", "Fork", "Gabel"),
    ("spoon", "Spoon", "Löffel"),
    ("knife", "Knife", "Messer"),
    ("pot", "Pot", "Topf"),
    ("pan", "Pan", "Pfanne"),
    ("oven", "Oven", "Ofen"),
    ("grill", "Grill", "Grill"),
    ("fireplace", "Fireplace", "Kamin"),
    ("chimney", "Chimney", "Schornstein"),
    ("windmill", "Windmill", "Windmühle"),
    ("turbine", "Turbine", "Windrad"),
    ("solar-panel", "Solar Panel", "Solaranlage"),
    ("satellite", "Satellite", "Satellit"),
    ("antenna", "Antenna", "Antenne"),
    ("crane", "Crane", "Kran"),
    ("tractor", "Tractor", "Traktor"),
    ("excavator", "Excavator", "Bagger"),
    ("lighthouse-lamp", "Lighthouse Lamp", "Leuchtfeuer"),
    ("buoy", "Buoy", "Boje"),
    ("dock-post", "Dock Post", "Poller"),
    ("pebble", "Pebble", "Kieselstein"),
    ("rock", "Rock", "Fels"),
    ("boulder", "Boulder", "Felsbrocken"),
    ("sand", "Sand", "Sand"),
    ("shell", "Shell", "Muschel"),
    ("coral", "Coral", "Koralle"),
    ("feather", "Feather", "Feder"),
    ("nest", "Nest", "Nest"),
    ("egg", "Egg", "Ei"),
    ("cobweb", "Cobweb", "Spinnennetz"),
    ("icicle", "Icicle", "Eiszapfen"),
    ("snowflake", "Snowflake", "Schneeflocke"),
    ("puddle", "Puddle", "Pfütze"),
    ("wave", "Wave", "Welle"),
    ("cloud", "Cloud", "Wolke"),
    ("moon", "Moon", "Mond"),
    ("star", "Star", "Stern"),
    ("rainbow", "Rainbow", "Regenbogen"),
    ("screenshot", "Screenshot", "Bildschirmfoto", "phone or computer screen screenshot with user interface"),
    ("document-receipt", "Document / Receipt", "Dokument / Beleg", "photo of a paper document, receipt, or invoice"),
    ("meme-text", "Meme / Text Graphic", "Meme / Textgrafik", "internet meme or graphic with large overlay text"),
    ("pocket-shot", "Pocket Shot", "Hosentaschenfoto", "accidental blurry dark pocket shot or covered camera lens"),
)

_LIGHT_RAW: tuple[tuple[str, str, str] | tuple[str, str, str, str], ...] = (
    ("sunset", "Sunset", "Sonnenuntergang"),
    ("sunrise", "Sunrise", "Sonnenaufgang"),
    ("golden-hour", "Golden Hour", "Goldene Stunde"),
    ("blue-hour", "Blue Hour", "Blaue Stunde"),
    ("twilight", "Twilight", "Dämmerung"),
    ("night", "Night", "Nacht"),
    ("night-sky", "Night Sky", "Nachthimmel"),
    ("milky-way", "Milky Way", "Milchstraße"),
    ("fog", "Fog", "Nebel"),
    ("mist", "Mist", "Dunst"),
    ("rain", "Rain", "Regen"),
    ("storm", "Storm", "Sturm"),
    ("lightning", "Lightning", "Blitz"),
    ("snowfall", "Snowfall", "Schneefall"),
    ("hail", "Hail", "Hagel"),
    ("cloudy", "Cloudy", "Bewölkt"),
    ("overcast", "Overcast", "Bedeckt"),
    ("sunny", "Sunny", "Sonnig"),
    ("sunbeam", "Sunbeam", "Sonnenstrahl"),
    ("lens-flare", "Lens Flare", "Blendenfleck"),
    ("backlight", "Backlight", "Gegenlicht"),
    ("silhouette", "Silhouette", "Silhouette"),
    ("shadow", "Shadow", "Schatten"),
    ("reflection", "Reflection", "Spiegelung"),
    ("bokeh", "Bokeh", "Bokeh"),
    ("neon", "Neon", "Neonlicht"),
    ("candlelight", "Candlelight", "Kerzenlicht"),
    ("firelight", "Firelight", "Feuerschein"),
    ("spotlight", "Spotlight", "Scheinwerfer"),
    ("stage-light", "Stage Light", "Bühnenlicht"),
    ("window-light", "Window Light", "Fensterlicht"),
    ("rim-light", "Rim Light", "Streiflicht"),
    ("high-key", "High Key", "High-Key"),
    ("low-key", "Low Key", "Low-Key"),
    ("hdr-light", "HDR Light", "HDR-Licht", "high dynamic range lighting"),
    ("harsh-light", "Harsh Light", "Hartes Licht"),
    ("soft-light", "Soft Light", "Weiches Licht"),
    ("dappled-light", "Dappled Light", "Lichtspiel"),
    ("starlight", "Starlight", "Sternenlicht"),
    ("moonlight", "Moonlight", "Mondlicht"),
    ("backlit-silhouette", "Backlit Silhouette", "Gegenlicht-Silhouette", "backlit silhouette photograph"),
    ("macro-bokeh", "Macro Bokeh", "Makro-Bokeh", "macro close-up photo with creamy bokeh background"),
    ("black-and-white-photo", "Black & White Photo", "Schwarz-Weiß-Foto", "artistic black and white monochrome photograph"),
)

_ACTIVITY_RAW: tuple[tuple[str, str, str] | tuple[str, str, str, str], ...] = (
    ("hiking", "Hiking", "Wandern"),
    ("climbing", "Climbing", "Klettern"),
    ("camping", "Camping", "Camping"),
    ("cycling", "Cycling", "Radfahren"),
    ("running", "Running", "Laufen"),
    ("walking", "Walking", "Spazieren"),
    ("swimming", "Swimming", "Schwimmen"),
    ("surfing", "Surfing", "Surfen"),
    ("sailing", "Sailing", "Segeln"),
    ("kayaking", "Kayaking", "Kajakfahren"),
    ("skiing", "Skiing", "Skifahren"),
    ("snowboarding", "Snowboarding", "Snowboarden"),
    ("skating", "Skating", "Skaten"),
    ("fishing", "Fishing", "Angeln"),
    ("gardening", "Gardening", "Gärtnern"),
    ("cooking", "Cooking", "Kochen"),
    ("baking", "Baking", "Backen"),
    ("dining", "Dining", "Essen gehen"),
    ("picnic", "Picnic", "Picknick"),
    ("barbecue", "Barbecue", "Grillen"),
    ("shopping", "Shopping", "Einkaufen"),
    ("reading", "Reading", "Lesen"),
    ("writing", "Writing", "Schreiben"),
    ("painting-art", "Painting", "Malen", "person painting art"),
    ("music", "Music", "Musik"),
    ("concert", "Concert", "Konzert"),
    ("festival", "Festival", "Festival"),
    ("dancing", "Dancing", "Tanzen"),
    ("theater", "Theater", "Theater"),
    ("sports", "Sports", "Sport"),
    ("football", "Football", "Fußball"),
    ("basketball", "Basketball", "Basketball"),
    ("tennis", "Tennis", "Tennis"),
    ("golf", "Golf", "Golf"),
    ("yoga", "Yoga", "Yoga"),
    ("fitness", "Fitness", "Fitness"),
    ("boxing", "Boxing", "Boxen"),
    ("martial-arts", "Martial Arts", "Kampfsport"),
    ("birthday", "Birthday", "Geburtstag"),
    ("wedding", "Wedding", "Hochzeit"),
    ("graduation", "Graduation", "Abschluss"),
    ("celebration", "Celebration", "Feier"),
    ("parade", "Parade", "Parade"),
    ("travel", "Travel", "Reisen"),
    ("sightseeing", "Sightseeing", "Sightseeing"),
    ("commuting", "Commuting", "Pendeln"),
    ("working", "Working", "Arbeiten"),
    ("meeting", "Meeting", "Besprechung"),
    ("playing", "Playing", "Spielen"),
    ("relaxing", "Relaxing", "Entspannen"),
)

TAG_BANK: tuple[TagEntry, ...] = (
    *_build_entries("scene", _SCENE_RAW),
    *_build_entries("subject", _SUBJECT_RAW),
    *_build_entries("light", _LIGHT_RAW),
    *_build_entries("activity", _ACTIVITY_RAW),
)

TAG_BY_SLUG: dict[str, TagEntry] = {entry.slug: entry for entry in TAG_BANK}

# Deterministic (0-hallucination) tags: slug -> (en_label, de_label, group)
DETERMINISTIC_TAG_LABELS: dict[str, tuple[str, str, str]] = {
    "portrait": ("Portrait", "Porträt", "people"),
    "closeup": ("Close-Up", "Nahaufnahme", "people"),
    "couple": ("Couple", "Paar", "people"),
    "group": ("Group", "Gruppe", "people"),
    "smiling": ("Smiling", "Lächelnd", "expression"),
    "eye-contact": ("Eye Contact", "Blickkontakt", "expression"),
    "wide-angle": ("Wide Angle", "Weitwinkel", "optics"),
    "telephoto": ("Telephoto", "Teleobjektiv", "optics"),
    "long-exposure": ("Long Exposure", "Langzeitbelichtung", "optics"),
    "flash": ("Flash", "Blitz", "optics"),
    "black-and-white": ("Black & White", "Schwarz-Weiß", "optics"),
    "spring": ("Spring", "Frühling", "season"),
    "summer": ("Summer", "Sommer", "season"),
    "autumn": ("Autumn", "Herbst", "season"),
    "winter": ("Winter", "Winter", "season"),
}


def get_all_tag_entries() -> tuple[TagEntry, ...]:
    """Returns the complete immutable curated tag bank."""
    return TAG_BANK


def get_tag_entry(slug: str) -> Optional[TagEntry]:
    """Looks up a curated AI tag entry by slug."""
    if not isinstance(slug, str):
        return None
    return TAG_BY_SLUG.get(slug.strip().lower())


def get_tag_label(slug: str, language: str = "en") -> str:
    """Returns the localized display label ('en' or 'de') for an AI or deterministic tag slug."""
    clean_slug = str(slug or "").strip().lower()
    lang = "de" if str(language or "en").strip().lower() == "de" else "en"
    entry = TAG_BY_SLUG.get(clean_slug)
    if entry is not None:
        return entry.de if lang == "de" else entry.en
    det = DETERMINISTIC_TAG_LABELS.get(clean_slug)
    if det is not None:
        return det[1] if lang == "de" else det[0]
    return clean_slug.replace("-", " ").title() if clean_slug else ""


def format_hierarchical_tag(
    category: str,
    slug: str,
    *,
    deterministic: bool = False,
) -> str:
    """Formats a canonical hierarchical tag string for XMP / darktable / Lightroom.

    - AI tags: `dupfinder|ai|<category>|<slug>`
    - Deterministic tags: `dupfinder|auto|<slug>`
    """
    clean_slug = str(slug or "").strip().lower().replace("|", "-")
    if deterministic:
        return f"dupfinder|auto|{clean_slug}"
    clean_cat = str(category or "scene").strip().lower().replace("|", "-")
    return f"dupfinder|ai|{clean_cat}|{clean_slug}"


def tag_bank_hash() -> str:
    """Returns a deterministic SHA-256 hex digest over the canonical tag bank."""
    canonical = [
        [entry.slug, entry.category, entry.clip_term]
        for entry in TAG_BANK
    ]
    payload = json.dumps(canonical, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


__all__ = [
    "CATEGORY_CAPS",
    "DETERMINISTIC_TAG_LABELS",
    "TAG_BANK",
    "TAG_BY_SLUG",
    "TagEntry",
    "VALID_CATEGORIES",
    "format_hierarchical_tag",
    "get_all_tag_entries",
    "get_tag_entry",
    "get_tag_label",
    "tag_bank_hash",
]
