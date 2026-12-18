"""Pluggable semantic text-to-image search (CLIP ViT-B/32 INT8) & ONNX Model Manager.

Architecture:
- `BaseTextEncoder` + `TEXT_ENCODER_REGISTRY` / `register_text_encoder()` provide a
  clean extension point for future multilingual encoders (e.g. Multilingual-CLIP / SigLIP2)
  without modifying the scan engine.
- `ClipBPETokenizer` implements OpenAI CLIP byte-level BPE in pure Python (0 ML framework deps).
- `DE_TO_EN_PHOTO_TERMS` + `translate_query_de_to_en()` translate common German photo terms
  to English for OpenAI CLIP ViT-B/32.
- `MODEL_CATALOG`, `get_model_catalog()`, `download_catalog_model()`, and `delete_catalog_model()`
  provide allowlisted HTTPS downloads with SHA-256 verification and atomic `.part` -> `os.replace`.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from functools import lru_cache
import gc
import hashlib
import html
import http.client
import json
import logging
import math
import os
import re
import ssl
import threading
import weakref
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

import numpy as np

from config import APP_VERSION, MODELS_DIR

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Sensitivity Calibration
# ---------------------------------------------------------------------------

SENSITIVITY_THRESHOLDS: dict[str, float] = {
    "strict": 0.27,
    "balanced": 0.22,
    "broad": 0.18,
}


def normalize_sensitivity(sensitivity: Optional[str]) -> str:
    if isinstance(sensitivity, str):
        key = sensitivity.strip().lower()
        if key in SENSITIVITY_THRESHOLDS:
            return key
    return "balanced"


def calibrate_clip_score(raw_cosine: float) -> float:
    """Maps raw CLIP text-image cosine similarity (~0.15..0.35+) to a 0.0..100.0 relevance score."""
    val = (float(raw_cosine) - 0.15) / 0.20 * 100.0
    return round(max(0.0, min(100.0, val)), 1)


def _l2_normalize(vec: np.ndarray) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(arr))
    if norm > 1e-12:
        return (arr / norm).astype(np.float32)
    return arr.astype(np.float32)


# ---------------------------------------------------------------------------
# Built-in German -> English Photo Search Dictionary (400+ curated terms)
# ---------------------------------------------------------------------------

DE_TO_EN_PHOTO_TERMS: dict[str, str] = {
    # Nature & Landscapes
    "strand": "beach",
    "strände": "beaches",
    "straende": "beaches",
    "sonnenuntergang": "sunset",
    "sonnenaufgang": "sunrise",
    "meer": "ocean sea",
    "ozean": "ocean",
    "küste": "coast",
    "kueste": "coast",
    "insel": "island",
    "inseln": "islands",
    "welle": "wave",
    "wellen": "waves",
    "sand": "sand",
    "düne": "dune",
    "duene": "dune",
    "dünen": "dunes",
    "duenen": "dunes",
    "muschel": "seashell",
    "muscheln": "seashells",
    "berg": "mountain",
    "berge": "mountains",
    "gebirge": "mountains",
    "alpen": "alps mountains",
    "gipfel": "mountain peak",
    "hügel": "hill",
    "huegel": "hill",
    "tal": "valley",
    "schlucht": "canyon",
    "höhle": "cave",
    "hoehle": "cave",
    "vulkan": "volcano",
    "gletscher": "glacier",
    "wald": "forest",
    "wälder": "forests",
    "waelder": "forests",
    "dschungel": "jungle",
    "baum": "tree",
    "bäume": "trees",
    "baeume": "trees",
    "palme": "palm tree",
    "palmen": "palm trees",
    "tanne": "pine tree",
    "eiche": "oak tree",
    "blume": "flower",
    "blumen": "flowers",
    "blüte": "blossom",
    "bluete": "blossom",
    "blüten": "blossoms",
    "blueten": "blossoms",
    "rose": "rose",
    "rosen": "roses",
    "tulpe": "tulip",
    "tulpen": "tulips",
    "sonnenblume": "sunflower",
    "sonnenblumen": "sunflowers",
    "orchidee": "orchid",
    "lavendel": "lavender",
    "kaktus": "cactus",
    "pflanze": "plant",
    "pflanzen": "plants",
    "pilz": "mushroom",
    "pilze": "mushrooms",
    "wiese": "meadow",
    "wiesen": "meadows",
    "feld": "field",
    "felder": "fields",
    "gras": "grass",
    "moos": "moss",
    "blatt": "leaf",
    "blätter": "leaves",
    "blaetter": "leaves",
    "holz": "wood",
    "garten": "garden",
    "park": "park",
    "see": "lake",
    "seen": "lakes",
    "fluss": "river",
    "flüsse": "rivers",
    "fluesse": "rivers",
    "bach": "stream",
    "wasserfall": "waterfall",
    "wasser": "water",
    "teich": "pond",
    "ufer": "shore",
    "wüste": "desert",
    "wueste": "desert",
    "felsen": "rocks",
    "klippe": "cliff",
    "klippen": "cliffs",
    "stein": "stone",
    "steine": "stones",
    "himmel": "sky",
    "wolke": "cloud",
    "wolken": "clouds",
    "regenbogen": "rainbow",
    "stern": "star",
    "sterne": "stars",
    "sternenhimmel": "starry night sky",
    "mond": "moon",
    "vollmond": "full moon",
    "sonne": "sun",
    "feuer": "fire",
    "lagerfeuer": "campfire",
    "flamme": "flame",
    "rauch": "smoke",
    "natur": "nature",
    "landschaft": "landscape",
    # Weather & Seasons
    "schnee": "snow",
    "schneeflocke": "snowflake",
    "schneemann": "snowman",
    "eis": "ice",
    "frost": "frost",
    "regen": "rain",
    "pfütze": "puddle",
    "pfuetze": "puddle",
    "regenschirm": "umbrella",
    "schirm": "umbrella",
    "nebel": "fog",
    "sturm": "storm",
    "wind": "wind",
    "gewitter": "thunderstorm",
    "blitz": "lightning",
    "winter": "winter",
    "sommer": "summer",
    "herbst": "autumn",
    "frühling": "spring",
    "fruehling": "spring",
    "nacht": "night",
    "abend": "evening",
    "morgen": "morning",
    "tag": "day",
    "schatten": "shadow",
    "licht": "light",
    "polarlicht": "aurora borealis",
    # Animals
    "hund": "dog",
    "hunde": "dogs",
    "welpe": "puppy",
    "welpen": "puppies",
    "katze": "cat",
    "katzen": "cats",
    "kätzchen": "kitten",
    "kaetzchen": "kitten",
    "kater": "cat",
    "vogel": "bird",
    "vögel": "birds",
    "voegel": "birds",
    "adler": "eagle",
    "eule": "owl",
    "möwe": "seagull",
    "moewe": "seagull",
    "papagei": "parrot",
    "pinguin": "penguin",
    "flamingo": "flamingo",
    "taube": "pigeon",
    "storch": "stork",
    "pferd": "horse",
    "pferde": "horses",
    "pony": "pony",
    "esel": "donkey",
    "kuh": "cow",
    "kühe": "cows",
    "kuehe": "cows",
    "schaf": "sheep",
    "schafe": "sheep",
    "ziege": "goat",
    "ziegen": "goats",
    "schwein": "pig",
    "schweine": "pigs",
    "huhn": "chicken",
    "hühner": "chickens",
    "huehner": "chickens",
    "hahn": "rooster",
    "ente": "duck",
    "enten": "ducks",
    "gans": "goose",
    "schwan": "swan",
    "fisch": "fish",
    "fische": "fish",
    "hai": "shark",
    "wal": "whale",
    "delfin": "dolphin",
    "delphin": "dolphin",
    "qualle": "jellyfish",
    "krabbe": "crab",
    "schmetterling": "butterfly",
    "schmetterlinge": "butterflies",
    "biene": "bee",
    "bienen": "bees",
    "marienkäfer": "ladybug",
    "libelle": "dragonfly",
    "spinne": "spider",
    "ameise": "ant",
    "käfer": "beetle",
    "frosch": "frog",
    "eidechse": "lizard",
    "schlange": "snake",
    "hirsch": "deer",
    "reh": "deer",
    "elch": "moose",
    "fuchs": "fox",
    "wolf": "wolf",
    "eichhörnchen": "squirrel",
    "igel": "hedgehog",
    "bär": "bear",
    "baer": "bear",
    "eisbär": "polar bear",
    "panda": "panda",
    "löwe": "lion",
    "loewe": "lion",
    "tiger": "tiger",
    "leopard": "leopard",
    "elefant": "elephant",
    "elefanten": "elephants",
    "giraffe": "giraffe",
    "zebra": "zebra",
    "nashorn": "rhinoceros",
    "nilpferd": "hippopotamus",
    "känguru": "kangaroo",
    "koala": "koala",
    "affe": "monkey",
    "affen": "monkeys",
    "kaninchen": "rabbit",
    "hase": "rabbit",
    "hamster": "hamster",
    "meerschweinchen": "guinea pig",
    "maus": "mouse",
    "schildkröte": "turtle",
    "schildkroete": "turtle",
    "krokodil": "crocodile",
    "tier": "animal",
    "tiere": "animals",
    "haustier": "pet",
    "zoo": "zoo",
    # People, Family & Events
    "kind": "child",
    "kinder": "children",
    "junge": "boy",
    "mädchen": "girl",
    "maedchen": "girl",
    "baby": "baby",
    "kleinkind": "toddler",
    "familie": "family",
    "eltern": "parents",
    "mutter": "mother",
    "mama": "mother",
    "vater": "father",
    "papa": "father",
    "oma": "grandmother",
    "opa": "grandfather",
    "mann": "man",
    "männer": "men",
    "maenner": "men",
    "frau": "woman",
    "frauen": "women",
    "paar": "couple",
    "mensch": "person",
    "menschen": "people",
    "person": "person",
    "gruppe": "group of people",
    "freunde": "friends",
    "freund": "friend",
    "porträt": "portrait",
    "portraet": "portrait",
    "selfie": "selfie",
    "gesicht": "face",
    "auge": "eye",
    "augen": "eyes",
    "hand": "hand",
    "hände": "hands",
    "haende": "hands",
    "lächeln": "smiling",
    "laecheln": "smiling",
    "lachen": "laughing",
    "umarmung": "hug",
    "kuss": "kiss",
    "hochzeit": "wedding",
    "braut": "bride",
    "bräutigam": "groom",
    "ring": "ring",
    "ringe": "rings",
    "strauß": "bouquet",
    "blumenstrauß": "flower bouquet",
    "geburtstag": "birthday",
    "party": "party",
    "feier": "celebration",
    "fest": "festival",
    "festival": "festival",
    "konzert": "concert",
    "bühne": "stage",
    "buehne": "stage",
    "tanz": "dance",
    "tanzen": "dancing",
    "musik": "music",
    "urlaub": "vacation",
    "ferien": "vacation",
    "reise": "travel",
    "reisen": "travel",
    "ausflug": "trip excursion",
    "camping": "camping",
    "zelt": "tent",
    "picknick": "picnic",
    "weihnachten": "christmas",
    "weihnachtsbaum": "christmas tree",
    "weihnachtsmarkt": "christmas market",
    "geschenk": "gift present",
    "geschenke": "gifts presents",
    "ostern": "easter",
    "osterei": "easter egg",
    "halloween": "halloween",
    "kürbis": "pumpkin",
    "kuerbis": "pumpkin",
    "karneval": "carnival",
    "feuerwerk": "fireworks",
    "silvester": "new year fireworks",
    "luftballon": "balloon",
    "ballon": "balloon",
    "ballons": "balloons",
    # Vehicles & Transport
    "auto": "car",
    "autos": "cars",
    "wagen": "car",
    "sportwagen": "sports car",
    "oldtimer": "vintage car",
    "wohnmobil": "camper van",
    "fahrzeug": "vehicle",
    "motorrad": "motorcycle",
    "roller": "scooter",
    "fahrrad": "bicycle",
    "fahrräder": "bicycles",
    "rad": "bicycle",
    "bus": "bus",
    "straßenbahn": "tram",
    "strassenbahn": "tram",
    "zug": "train",
    "züge": "trains",
    "bahn": "train",
    "lokomotive": "locomotive",
    "flugzeug": "airplane",
    "flugzeuge": "airplanes",
    "hubschrauber": "helicopter",
    "rakete": "rocket",
    "boot": "boat",
    "boote": "boats",
    "schiff": "ship",
    "schiffe": "ships",
    "segelboot": "sailboat",
    "yacht": "yacht",
    "kajak": "kayak",
    "kanu": "canoe",
    "fähre": "ferry",
    "faehre": "ferry",
    "lkw": "truck",
    "lastwagen": "truck",
    "traktor": "tractor",
    "bagger": "excavator",
    "feuerwehr": "fire truck",
    "polizei": "police car",
    "krankenwagen": "ambulance",
    "straße": "street road",
    "strasse": "street road",
    "straßen": "streets",
    "weg": "path trail",
    "pfad": "trail",
    "autobahn": "highway",
    "ampel": "traffic light",
    "parkplatz": "parking lot",
    # Architecture & Places
    "haus": "house",
    "häuser": "houses",
    "haeuser": "houses",
    "hütte": "cabin hut",
    "huette": "cabin hut",
    "gebäude": "building",
    "gebaeude": "building",
    "hochhaus": "skyscraper",
    "wolkenkratzer": "skyscraper",
    "stadt": "city",
    "innenstadt": "downtown city",
    "skyline": "skyline",
    "dorf": "village",
    "altstadt": "old town",
    "markt": "market",
    "marktplatz": "market square",
    "platz": "square plaza",
    "kirche": "church",
    "dom": "cathedral",
    "kathedrale": "cathedral",
    "kloster": "monastery",
    "tempel": "temple",
    "moschee": "mosque",
    "schloss": "castle",
    "burg": "castle",
    "ruine": "ruin",
    "denkmal": "monument",
    "statue": "statue",
    "brunnen": "fountain",
    "brücke": "bridge",
    "bruecke": "bridge",
    "brücken": "bridges",
    "turm": "tower",
    "leuchtturm": "lighthouse",
    "windmühle": "windmill",
    "hafen": "harbor",
    "steg": "pier dock",
    "bahnhof": "train station",
    "flughafen": "airport",
    "hotel": "hotel",
    "museum": "museum",
    "bibliothek": "library",
    "schule": "school",
    "universität": "university",
    "stadion": "stadium",
    "schwimmbad": "swimming pool",
    "pool": "swimming pool",
    "spielplatz": "playground",
    "bauernhof": "farm",
    "scheune": "barn",
    "dach": "roof",
    "wand": "wall",
    "mauer": "wall",
    "zaun": "fence",
    "tor": "gate",
    "fenster": "window",
    "tür": "door",
    "tuer": "door",
    "balkon": "balcony",
    "terrasse": "terrace patio",
    "treppe": "stairs",
    "zimmer": "room",
    "küche": "kitchen",
    "kueche": "kitchen",
    "wohnzimmer": "living room",
    "schlafzimmer": "bedroom",
    "badezimmer": "bathroom",
    "büro": "office",
    "buero": "office",
    "werkstatt": "workshop",
    "garage": "garage",
    # Food & Drinks
    "essen": "food",
    "gericht": "dish meal",
    "mahlzeit": "meal",
    "frühstück": "breakfast",
    "fruehstueck": "breakfast",
    "mittagessen": "lunch",
    "abendessen": "dinner",
    "buffet": "buffet",
    "grillen": "barbecue grill",
    "grill": "barbecue grill",
    "kaffee": "coffee",
    "espresso": "espresso coffee",
    "cappuccino": "cappuccino coffee",
    "tee": "tea",
    "kakao": "hot chocolate",
    "saft": "juice",
    "cocktail": "cocktail",
    "bier": "beer",
    "wein": "wine",
    "rotwein": "red wine",
    "weißwein": "white wine",
    "sekt": "champagne",
    "champagner": "champagne",
    "kuchen": "cake",
    "torte": "cake",
    "keks": "cookie",
    "kekse": "cookies",
    "plätzchen": "cookies",
    "muffin": "muffin",
    "waffel": "waffle",
    "pfannkuchen": "pancake",
    "schokolade": "chocolate",
    "süßigkeiten": "candy sweets",
    "brot": "bread",
    "brötchen": "bread roll",
    "brezel": "pretzel",
    "croissant": "croissant",
    "pizza": "pizza",
    "pasta": "pasta",
    "nudeln": "noodles pasta",
    "spaghetti": "spaghetti",
    "burger": "burger",
    "pommes": "french fries",
    "sushi": "sushi",
    "suppe": "soup",
    "steak": "steak",
    "fleisch": "meat",
    "wurst": "sausage",
    "käse": "cheese",
    "kaese": "cheese",
    "ei": "egg",
    "eier": "eggs",
    "eiscreme": "ice cream",
    "speiseeis": "ice cream",
    "dessert": "dessert",
    "nachtisch": "dessert",
    "obst": "fruit",
    "früchte": "fruits",
    "apfel": "apple",
    "äpfel": "apples",
    "banane": "banana",
    "erdbeere": "strawberry",
    "erdbeeren": "strawberries",
    "kirsche": "cherry",
    "kirschen": "cherries",
    "trauben": "grapes",
    "zitrone": "lemon",
    "melone": "melon",
    "gemüse": "vegetables",
    "gemuese": "vegetables",
    "tomate": "tomato",
    "tomaten": "tomatoes",
    "kartoffel": "potato",
    "kartoffeln": "potatoes",
    "salat": "salad",
    "restaurant": "restaurant",
    "cafe": "cafe",
    "café": "cafe",
    "bäckerei": "bakery",
    "bar": "bar",
    # Sports & Outdoor Activities
    "sport": "sport",
    "fußball": "soccer ball",
    "fussball": "soccer ball",
    "basketball": "basketball",
    "tennis": "tennis",
    "golf": "golf",
    "schwimmen": "swimming",
    "tauchen": "diving",
    "surfen": "surfing",
    "segeln": "sailing",
    "ski": "skiing",
    "skifahren": "skiing",
    "snowboard": "snowboard",
    "schlitten": "sled",
    "wandern": "hiking",
    "klettern": "climbing",
    "joggen": "jogging running",
    "laufen": "running",
    "radfahren": "cycling",
    "reiten": "horse riding",
    "angeln": "fishing",
    "yoga": "yoga",
    "fitness": "fitness gym",
    # Clothing & Accessories
    "kleidung": "clothing",
    "kleid": "dress",
    "rock": "skirt",
    "hose": "pants",
    "jeans": "jeans",
    "hemd": "shirt",
    "tshirt": "t-shirt",
    "pullover": "sweater",
    "jacke": "jacket",
    "mantel": "coat",
    "anzug": "suit",
    "bikini": "bikini",
    "badehose": "swimwear",
    "hut": "hat",
    "mütze": "beanie hat",
    "muetze": "beanie hat",
    "kappe": "cap",
    "schal": "scarf",
    "handschuhe": "gloves",
    "schuh": "shoe",
    "schuhe": "shoes",
    "stiefel": "boots",
    "turnschuhe": "sneakers",
    "brille": "glasses",
    "sonnenbrille": "sunglasses",
    "uhr": "watch clock",
    "armbanduhr": "wristwatch",
    "schmuck": "jewelry",
    "kette": "necklace",
    "tasche": "bag",
    "handtasche": "handbag",
    "rucksack": "backpack",
    "koffer": "suitcase",
    # Everyday Objects, Home, Tech & Documents
    "eimer": "bucket",
    "schaufel": "shovel",
    "sonnenschirm": "beach umbrella",
    "spielzeug": "toy",
    "puppe": "doll",
    "teddy": "teddy bear",
    "lego": "lego bricks",
    "stuhl": "chair",
    "sessel": "armchair",
    "sofa": "sofa couch",
    "couch": "couch",
    "tisch": "table",
    "schreibtisch": "desk",
    "bett": "bed",
    "schrank": "cabinet wardrobe",
    "regal": "shelf",
    "teppich": "carpet rug",
    "kissen": "pillow",
    "decke": "blanket",
    "vase": "vase",
    "tasse": "cup mug",
    "glas": "glass",
    "flasche": "bottle",
    "teller": "plate",
    "topf": "pot",
    "pfanne": "pan",
    "messer": "knife",
    "buch": "book",
    "bücher": "books",
    "buecher": "books",
    "zeitung": "newspaper",
    "zeitschrift": "magazine",
    "notizbuch": "notebook",
    "stift": "pen pencil",
    "laptop": "laptop",
    "computer": "computer",
    "tastatur": "keyboard",
    "monitor": "monitor screen",
    "tablet": "tablet",
    "handy": "smartphone",
    "smartphone": "smartphone",
    "telefon": "telephone",
    "kopfhörer": "headphones",
    "kopfhoerer": "headphones",
    "lautsprecher": "speaker",
    "fernseher": "television",
    "kamera": "camera",
    "foto": "photo",
    "fotoapparat": "camera",
    "objektiv": "camera lens",
    "drohne": "drone",
    "werkzeug": "tool",
    "hammer": "hammer",
    "schlüssel": "key",
    "schluessel": "key",
    "ball": "ball",
    "gitarre": "guitar",
    "klavier": "piano",
    "geige": "violin",
    "schlagzeug": "drums",
    "kerze": "candle",
    "kerzen": "candles",
    "lampe": "lamp",
    "laterne": "lantern",
    "spiegel": "mirror",
    "bild": "picture painting",
    "gemälde": "painting",
    "gemaelde": "painting",
    "zeichnung": "drawing",
    "kunst": "art",
    "fahne": "flag",
    "flagge": "flag",
    "geld": "money",
    "münze": "coin",
    "dokument": "document",
    "dokumente": "documents",
    "rechnung": "receipt invoice",
    "quittung": "receipt",
    "brief": "letter",
    "postkarte": "postcard",
    "vertrag": "contract document",
    "ausweis": "id card",
    "reisepass": "passport",
    "pass": "passport",
    "ticket": "ticket",
    "karte": "map card",
    "landkarte": "map",
    "schild": "sign",
    "plakat": "poster",
    "text": "text",
    "bildschirm": "screen",
    "screenshot": "screenshot",
    "whiteboard": "whiteboard",
    "tafel": "chalkboard",
    # Colors
    "rot": "red",
    "blau": "blue",
    "grün": "green",
    "gruen": "green",
    "gelb": "yellow",
    "schwarz": "black",
    "weiß": "white",
    "weiss": "white",
    "orange": "orange",
    "lila": "purple",
    "violett": "purple",
    "rosa": "pink",
    "pink": "pink",
    "braun": "brown",
    "grau": "gray",
    "gold": "gold",
    "silber": "silver",
    "türkis": "turquoise",
    "bunt": "colorful",
    "dunkel": "dark",
    "hell": "bright",
}

_WORD_RE = re.compile(r"[^\W\d_]+", re.UNICODE)
_GERMAN_FUGENLAUTE: tuple[str, ...] = ("", "s", "es", "n", "en", "e")


def _split_german_compound(token: str) -> Optional[str]:
    """Splits an unknown German compound word (>= 6 chars) into two known dictionary terms.

    Supports optional German linking elements (Fugenlaute: '', 's', 'es', 'n', 'en', 'e').
    Examples:
        'sandstrand' -> 'sand beach'
        'geburtstagskuchen' -> 'birthday cake'
        'berggipfel' -> 'mountain peak'
        'hundespielzeug' -> 'dog toy'
    """
    low = token.lower()
    n = len(low)
    if n < 6:
        return None

    # Prefer shorter singular stems + Fugenlaut (e.g. 'hund' + 'e' + 'spielzeug' -> 'dog toy')
    for split_pos in range(3, n - 2):
        left = low[:split_pos]
        left_en = DE_TO_EN_PHOTO_TERMS.get(left)
        if left_en is None:
            continue
        rest = low[split_pos:]
        for fuge in _GERMAN_FUGENLAUTE:
            if fuge:
                if not rest.startswith(fuge):
                    continue
                right = rest[len(fuge) :]
            else:
                right = rest
            if len(right) < 3:
                continue
            right_en = DE_TO_EN_PHOTO_TERMS.get(right)
            if right_en is None:
                continue
            # Deduplicate adjacent repeated words (e.g. 'mountain' + 'mountain peak' -> 'mountain peak')
            left_words = left_en.split()
            right_words = right_en.split()
            if left_words and right_words and left_words[-1] == right_words[0]:
                combined = [*left_words, *right_words[1:]]
            else:
                combined = [*left_words, *right_words]
            return " ".join(combined)
    return None


def translate_query_de_to_en(query: str) -> tuple[str, bool]:
    """Translates known German photo search terms (including compounds) to English.

    Supports comma-separated terms, word boundaries, and German compound splitting.
    Returns `(translated_text, was_translated)`.
    """
    if not isinstance(query, str):
        return "", False
    cleaned = re.sub(r"\s+", " ", query.strip())
    if not cleaned:
        return "", False

    was_translated = False

    def _replace_word(match: re.Match[str]) -> str:
        nonlocal was_translated
        token = match.group(0)
        low = token.lower()
        en = DE_TO_EN_PHOTO_TERMS.get(low)
        if en is not None:
            was_translated = True
            return en
        compound_en = _split_german_compound(low)
        if compound_en is not None:
            was_translated = True
            return compound_en
        return token

    parts = [p.strip() for p in cleaned.split(",")]
    translated_parts: list[str] = []
    for part in parts:
        if not part:
            continue
        direct = DE_TO_EN_PHOTO_TERMS.get(part.lower())
        if direct is not None:
            was_translated = True
            translated_parts.append(direct)
        else:
            translated_parts.append(_WORD_RE.sub(_replace_word, part))

    result = ", ".join(translated_parts)
    return result, was_translated


_COMPOUND_TOKEN_RE = re.compile(
    r'(?P<comma>,)'
    r'|(?P<qsign>[+-])?"(?P<dquoted>[^"]*)"'
    r"|(?P<sqsign>[+-])?'(?P<squoted>[^']*)'"
    r'|(?P<bare>[^\s,]+)'
)


def parse_compound_query(raw_query: str) -> dict[str, Any]:
    """Parses a compound AI keyword query with optional `+` (required) and `-` (excluded) terms.

    Supports quoted phrases (`+"golden hour"`, `-"birthday cake"`), comma-separated terms,
    and automatic DE->EN translation (including German compound splitting) for both positive
    and negative terms.

    Raises `ValueError` if no positive search terms are present.
    """
    if not isinstance(raw_query, str):
        raise ValueError("Keyword query must include at least one positive search term.")
    cleaned = raw_query.strip()
    if not cleaned:
        raise ValueError("Keyword query must include at least one positive search term.")

    positive_terms: list[str] = []
    negative_terms: list[str] = []
    bare_buf: list[str] = []

    def _flush_bare() -> None:
        if bare_buf:
            phrase = " ".join(bare_buf).strip()
            if phrase:
                positive_terms.append(phrase)
            bare_buf.clear()

    for match in _COMPOUND_TOKEN_RE.finditer(cleaned):
        if match.group("comma") is not None:
            _flush_bare()
            continue

        dquoted = match.group("dquoted")
        if dquoted is not None:
            _flush_bare()
            term = re.sub(r"\s+", " ", dquoted).strip()
            if not term:
                continue
            if match.group("qsign") == "-":
                negative_terms.append(term)
            else:
                positive_terms.append(term)
            continue

        squoted = match.group("squoted")
        if squoted is not None:
            _flush_bare()
            term = re.sub(r"\s+", " ", squoted).strip()
            if not term:
                continue
            if match.group("sqsign") == "-":
                negative_terms.append(term)
            else:
                positive_terms.append(term)
            continue

        bare = match.group("bare")
        if bare is not None:
            if bare.startswith("-"):
                _flush_bare()
                term = bare[1:].strip()
                if term:
                    negative_terms.append(term)
            elif bare.startswith("+"):
                _flush_bare()
                term = bare[1:].strip()
                if term:
                    positive_terms.append(term)
            else:
                bare_buf.append(bare)

    _flush_bare()

    if not positive_terms:
        raise ValueError("Keyword query must include at least one positive search term.")

    positive_en: list[str] = []
    for term in positive_terms:
        translated, _ = translate_query_de_to_en(term)
        positive_en.append(translated or term)

    negative_en: list[str] = []
    for term in negative_terms:
        translated, _ = translate_query_de_to_en(term)
        negative_en.append(translated or term)

    return {
        "raw": raw_query,
        "positive_terms": positive_terms,
        "negative_terms": negative_terms,
        "positive_en": positive_en,
        "negative_en": negative_en,
    }


def score_compound_query_embeddings(
    img_matrix: np.ndarray,
    pos_vecs: np.ndarray,
    neg_vecs: Optional[np.ndarray],
    neg_penalty: float = 0.65,
    neg_floor: float = 0.23,
) -> np.ndarray:
    """Computes combined CLIP similarity scores for positive (+) and negative (-) query vectors.

    - Single positive term (`P == 1`): cosine similarity directly.
    - Multiple positive terms (`P > 1`): `0.5 * mean(pos_sims) + 0.5 * min(pos_sims)` so
      images matching *all* positive terms outrank images matching only one.
    - Negative terms (`M >= 1`): subtracts `neg_penalty * max(0.0, max_neg_sim - neg_floor)`.
    """
    imgs = np.asarray(img_matrix, dtype=np.float32)
    if imgs.ndim == 1:
        imgs = imgs.reshape(1, -1)
    if imgs.shape[0] == 0:
        return np.empty((0,), dtype=np.float32)

    pos = np.asarray(pos_vecs, dtype=np.float32)
    if pos.ndim == 1:
        pos = pos.reshape(1, -1)
    if pos.shape[0] == 0:
        raise ValueError("pos_vecs must contain at least one positive embedding vector.")

    pos_sims = imgs @ pos.T
    if pos.shape[0] == 1:
        pos_score = pos_sims[:, 0].astype(np.float32, copy=False)
    else:
        pos_score = (0.5 * np.mean(pos_sims, axis=1) + 0.5 * np.min(pos_sims, axis=1)).astype(
            np.float32
        )

    if neg_vecs is not None:
        neg = np.asarray(neg_vecs, dtype=np.float32)
        if neg.ndim == 1 and neg.size > 0:
            neg = neg.reshape(1, -1)
        if neg.ndim == 2 and neg.shape[0] > 0:
            neg_sims = imgs @ neg.T
            max_neg = np.max(neg_sims, axis=1)
            penalty = float(neg_penalty) * np.maximum(0.0, max_neg - float(neg_floor))
            pos_score = (pos_score - penalty).astype(np.float32)

    return pos_score


# ---------------------------------------------------------------------------
# Pure-Python OpenAI CLIP Byte-Level BPE Tokenizer
# ---------------------------------------------------------------------------

@lru_cache(maxsize=1)
def _bytes_to_unicode() -> dict[int, str]:
    """Standard GPT-2 / OpenAI CLIP byte-to-unicode mapping."""
    bs = (
        list(range(ord("!"), ord("~") + 1))
        + list(range(ord("¡"), ord("¬") + 1))
        + list(range(ord("®"), ord("ÿ") + 1))
    )
    cs = list(bs)
    n = 0
    for b in range(256):
        if b not in bs:
            bs.append(b)
            cs.append(256 + n)
            n += 1
    return dict(zip(bs, (chr(c) for c in cs)))


def _get_pairs(word: tuple[str, ...]) -> set[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    if len(word) < 2:
        return pairs
    prev_char = word[0]
    for char in word[1:]:
        pairs.add((prev_char, char))
        prev_char = char
    return pairs


def _basic_clean(text: str) -> str:
    text = html.unescape(html.unescape(text))
    return text.strip()


def _whitespace_clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


class ClipBPETokenizer:
    """Pure-Python OpenAI CLIP Byte-Level BPE tokenizer (no `transformers`/`torch` dependency)."""

    BOS_TOKEN = "<|startoftext|>"
    EOS_TOKEN = "<|endoftext|>"
    CONTEXT_LENGTH = 77

    _TOKEN_PAT = re.compile(
        r"<\|startoftext\|>|<\|endoftext\|>|'s|'t|'re|'ve|'m|'ll|'d|"
        r"[^\W\d_]+|\d|[^\s\w]+",
        re.IGNORECASE | re.UNICODE,
    )

    def __init__(self, vocab_path: str, merges_path: str) -> None:
        if not os.path.isfile(vocab_path):
            raise FileNotFoundError(f"CLIP vocab file not found: {vocab_path}")
        if not os.path.isfile(merges_path):
            raise FileNotFoundError(f"CLIP merges file not found: {merges_path}")

        with open(vocab_path, "r", encoding="utf-8") as f:
            self.encoder: dict[str, int] = json.load(f)

        with open(merges_path, "r", encoding="utf-8") as f:
            raw_lines = [line.strip() for line in f if line.strip()]
        if raw_lines and raw_lines[0].startswith("#version"):
            raw_lines = raw_lines[1:]
        merges = [tuple(line.split()) for line in raw_lines if len(line.split()) == 2]
        self.bpe_ranks: dict[tuple[str, str], int] = {
            (m[0], m[1]): idx for idx, m in enumerate(merges)
        }
        self.byte_encoder: dict[int, str] = _bytes_to_unicode()
        self.cache: dict[str, str] = {
            self.BOS_TOKEN: self.BOS_TOKEN,
            self.EOS_TOKEN: self.EOS_TOKEN,
        }
        self.bos_token_id: int = int(self.encoder.get(self.BOS_TOKEN, 49406))
        self.eos_token_id: int = int(self.encoder.get(self.EOS_TOKEN, 49407))

    def bpe(self, token: str) -> str:
        cached = self.cache.get(token)
        if cached is not None:
            return cached
        if not token:
            return ""
        word: tuple[str, ...] = tuple(token[:-1]) + (token[-1] + "</w>",)
        pairs = _get_pairs(word)
        if not pairs:
            res = token + "</w>"
            self.cache[token] = res
            return res

        while True:
            bigram = min(pairs, key=lambda pair: self.bpe_ranks.get(pair, float("inf")))
            if bigram not in self.bpe_ranks:
                break
            first, second = bigram
            new_word: list[str] = []
            i = 0
            while i < len(word):
                try:
                    j = word.index(first, i)
                    new_word.extend(word[i:j])
                    i = j
                except ValueError:
                    new_word.extend(word[i:])
                    break

                if i < len(word) - 1 and word[i] == first and word[i + 1] == second:
                    new_word.append(first + second)
                    i += 2
                else:
                    new_word.append(word[i])
                    i += 1
            word = tuple(new_word)
            if len(word) == 1:
                break
            pairs = _get_pairs(word)

        result = " ".join(word)
        self.cache[token] = result
        return result

    def encode_ids(self, text: str) -> list[int]:
        cleaned = _whitespace_clean(_basic_clean(text)).lower()
        bpe_tokens: list[int] = []
        for match in self._TOKEN_PAT.findall(cleaned):
            encoded_bytes = "".join(
                self.byte_encoder[b] for b in match.encode("utf-8")
            )
            for bpe_tok in self.bpe(encoded_bytes).split(" "):
                tok_id = self.encoder.get(bpe_tok)
                if tok_id is not None:
                    bpe_tokens.append(tok_id)
        return bpe_tokens

    def encode(self, text: str, context_length: int = CONTEXT_LENGTH) -> np.ndarray:
        """Encodes `text` into an int64 NumPy array of shape `(1, context_length)`."""
        token_ids = self.encode_ids(text)
        max_body = max(0, context_length - 2)
        if len(token_ids) > max_body:
            token_ids = token_ids[:max_body]
        seq = [self.bos_token_id, *token_ids, self.eos_token_id]
        arr = np.full((1, context_length), self.eos_token_id, dtype=np.int64)
        arr[0, : len(seq)] = seq
        return arr


# ---------------------------------------------------------------------------
# Pluggable Text Encoder Architecture & Registry
# ---------------------------------------------------------------------------

class BaseTextEncoder(ABC):
    """Abstract base class for pluggable text-to-image encoders (EN-CLIP, Multilingual-CLIP, SigLIP2)."""

    encoder_id: str = ""
    display_name: str = ""
    language_mode: str = "en"
    paired_vision_model: str = ""
    embedding_dim: int = 512

    def __init__(self, models_dir: str = MODELS_DIR) -> None:
        self.models_dir = models_dir
        self.last_query_info: dict[str, Any] = {}

    @abstractmethod
    def is_ready(self) -> bool:
        """Returns True if all required model and tokenizer files are installed."""

    @abstractmethod
    def encode_query_with_meta(self, query: str) -> tuple[np.ndarray, dict[str, Any]]:
        """Encodes a user query into an L2-normalized float32 vector plus translation/encoder metadata."""

    def encode_query(self, query: str) -> np.ndarray:
        """Encodes a user query into a 1D L2-normalized float32 embedding vector."""
        vec, _meta = self.encode_query_with_meta(query)
        return vec

    def close(self) -> None:
        """Releases any underlying runtime resources."""


TEXT_ENCODER_REGISTRY: dict[str, type[BaseTextEncoder]] = {}


def register_text_encoder(encoder_id: str, cls: type[BaseTextEncoder]) -> None:
    """Registers a `BaseTextEncoder` implementation under `encoder_id`."""
    if not isinstance(encoder_id, str) or not encoder_id.strip():
        raise ValueError("encoder_id must be a non-empty string")
    TEXT_ENCODER_REGISTRY[encoder_id.strip()] = cls


def get_text_encoder(
    encoder_id: str = "clip-vit-b32-text-int8",
    models_dir: str = MODELS_DIR,
) -> BaseTextEncoder:
    cls = TEXT_ENCODER_REGISTRY.get(encoder_id)
    if cls is None:
        raise ValueError(f"Unknown text encoder: {encoder_id}")
    return cls(models_dir=models_dir)


class ClipTextEncoder(BaseTextEncoder):
    """OpenAI CLIP ViT-B/32 INT8 ONNX text encoder with DE->EN dictionary & prompt ensembling."""

    encoder_id = "clip-vit-b32-text-int8"
    display_name = "CLIP ViT-B/32 Text (INT8)"
    language_mode = "en+de-dict"
    paired_vision_model = "clip-vit-b32-vision-int8.onnx"
    embedding_dim = 512

    MODEL_FILE = "clip-vit-b32-text-int8.onnx"
    VOCAB_FILE = "clip-vit-b32-vocab.json"
    MERGES_FILE = "clip-vit-b32-merges.txt"

    _instances_lock = threading.Lock()
    _instances: weakref.WeakSet[ClipTextEncoder] = weakref.WeakSet()

    def __init__(self, models_dir: str = MODELS_DIR) -> None:
        super().__init__(models_dir=models_dir)
        self._lock = threading.Lock()
        self._session: Any = None
        self._input_name: Optional[str] = None
        self._output_index: int = 0
        self._tokenizer: Optional[ClipBPETokenizer] = None
        with self._instances_lock:
            self._instances.add(self)

    def _file_paths(self) -> tuple[str, str, str]:
        return (
            os.path.join(self.models_dir, self.MODEL_FILE),
            os.path.join(self.models_dir, self.VOCAB_FILE),
            os.path.join(self.models_dir, self.MERGES_FILE),
        )

    def is_ready(self) -> bool:
        model_p, vocab_p, merges_p = self._file_paths()
        return (
            os.path.isfile(model_p)
            and os.path.isfile(vocab_p)
            and os.path.isfile(merges_p)
        )

    def _ensure_loaded(self) -> None:
        with self._lock:
            if self._session is not None and self._tokenizer is not None:
                return
            model_p, vocab_p, merges_p = self._file_paths()
            if not os.path.isfile(model_p):
                raise FileNotFoundError(f"CLIP text encoder model not found: {model_p}")
            if not os.path.isfile(vocab_p) or not os.path.isfile(merges_p):
                raise FileNotFoundError("CLIP tokenizer files (vocab.json / merges.txt) not found.")

            import onnxruntime as ort  # type: ignore

            # INT8 models run on CPUExecutionProvider for stability across Windows GPU drivers
            sess = ort.InferenceSession(model_p, providers=["CPUExecutionProvider"])
            inp = sess.get_inputs()[0]
            outputs = sess.get_outputs()
            out_idx = 0
            for idx, out in enumerate(outputs):
                if "text_embeds" in out.name.lower() or "pooler_output" in out.name.lower():
                    out_idx = idx
                    break

            self._tokenizer = ClipBPETokenizer(vocab_p, merges_p)
            self._session = sess
            self._input_name = inp.name
            self._output_index = out_idx

    def _run_text(self, text: str) -> np.ndarray:
        self._ensure_loaded()
        with self._lock:
            tokenizer = self._tokenizer
            session = self._session
            input_name = self._input_name
            output_index = self._output_index
        if tokenizer is None or session is None or input_name is None:
            raise RuntimeError("CLIP text encoder session is not initialized.")
        input_ids = tokenizer.encode(text)
        raw = session.run(None, {input_name: input_ids})[output_index]
        return _l2_normalize(np.asarray(raw, dtype=np.float32))

    def encode_query_with_meta(self, query: str) -> tuple[np.ndarray, dict[str, Any]]:
        raw_query = (query or "").strip()
        if not raw_query:
            raise ValueError("Search query must not be empty.")

        translated_query, was_translated = translate_query_de_to_en(raw_query)
        effective_query = translated_query or raw_query

        # Prompt ensembling: average L2-normalized "a photo of <q>" and "<q>"
        v_prompt = self._run_text(f"a photo of {effective_query}")
        v_raw = self._run_text(effective_query)
        combined = _l2_normalize((v_prompt + v_raw) * 0.5)

        meta = {
            "query": raw_query,
            "translated_query": effective_query,
            "was_translated": was_translated,
            "encoder": self.encoder_id,
            "language_mode": self.language_mode,
        }
        self.last_query_info = dict(meta)
        return combined, meta

    def _encode_single_prompt(self, text_en: str) -> np.ndarray:
        """Encodes one English search term with CLIP prompt ensembling."""
        v_prompt = self._run_text(f"a photo of {text_en}")
        v_raw = self._run_text(text_en)
        return _l2_normalize((v_prompt + v_raw) * 0.5)

    def encode_compound_query(
        self, raw_query: str
    ) -> tuple[np.ndarray, Optional[np.ndarray], dict[str, Any]]:
        """Parses and encodes a compound (`+`/`-`) query into `(pos_vecs, neg_vecs, meta)`."""
        parsed = parse_compound_query(raw_query)
        pos_en: list[str] = parsed["positive_en"]
        neg_en: list[str] = parsed["negative_en"]

        pos_vecs = np.stack([self._encode_single_prompt(t) for t in pos_en], axis=0).astype(
            np.float32
        )
        neg_vecs: Optional[np.ndarray] = None
        if neg_en:
            neg_vecs = np.stack([self._encode_single_prompt(t) for t in neg_en], axis=0).astype(
                np.float32
            )

        translated_parts = [*pos_en, *[f"-{t}" for t in neg_en]]
        translated_summary = " ".join(translated_parts)
        was_translated = (
            [t.lower() for t in parsed["positive_terms"]] != [t.lower() for t in pos_en]
            or [t.lower() for t in parsed["negative_terms"]] != [t.lower() for t in neg_en]
        )

        meta: dict[str, Any] = {
            "query": raw_query.strip(),
            "translated_query": translated_summary,
            "was_translated": was_translated,
            "encoder": self.encoder_id,
            "language_mode": self.language_mode,
            "positive_terms": list(parsed["positive_terms"]),
            "negative_terms": list(parsed["negative_terms"]),
            "positive_en": list(pos_en),
            "negative_en": list(neg_en),
        }
        self.last_query_info = dict(meta)
        return pos_vecs, neg_vecs, meta

    def close(self) -> None:
        with self._lock:
            self._session = None
            self._tokenizer = None
            self._input_name = None


register_text_encoder(ClipTextEncoder.encoder_id, ClipTextEncoder)


def calibrate_siglip2_score(
    cosine_sim: float,
    logit_scale: float = 14.0,
    logit_bias: float = -3.2,
) -> float:
    """Maps a SigLIP 2 cosine similarity into a calibrated 0..1 sigmoid probability."""
    try:
        sim = float(cosine_sim)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(sim):
        return 0.0
    z = max(-40.0, min(40.0, sim * float(logit_scale) + float(logit_bias)))
    prob = 1.0 / (1.0 + math.exp(-z))
    return round(max(0.0, min(1.0, prob)), 4)


class SimpleJsonTokenizer:
    """Pure-Python HuggingFace `tokenizer.json` tokenizer with Viterbi Unigram DP & optional Rust `tokenizers` fast-path."""

    CONTEXT_LENGTH = 64

    def __init__(self, tokenizer_path: str) -> None:
        if not os.path.isfile(tokenizer_path):
            raise FileNotFoundError(f"Tokenizer file not found: {tokenizer_path}")

        self._rust_tokenizer: Any = None
        try:
            from tokenizers import Tokenizer as _RustTokenizer  # type: ignore

            self._rust_tokenizer = _RustTokenizer.from_file(tokenizer_path)
        except Exception:
            self._rust_tokenizer = None

        with open(tokenizer_path, "r", encoding="utf-8") as f:
            raw = json.load(f)

        vocab: dict[str, int] = {}
        scores: dict[str, float] = {}
        model = raw.get("model") if isinstance(raw, dict) else None
        if isinstance(model, dict):
            raw_vocab = model.get("vocab")
            if isinstance(raw_vocab, dict):
                for tok, tid in raw_vocab.items():
                    if isinstance(tok, str) and isinstance(tid, int):
                        vocab[tok] = tid
            elif isinstance(raw_vocab, list):
                # SentencePiece / Unigram list of [token, log_prob_score]
                for idx, entry in enumerate(raw_vocab):
                    if isinstance(entry, (list, tuple)) and entry and isinstance(entry[0], str):
                        tok = entry[0]
                        vocab[tok] = idx
                        if len(entry) >= 2 and isinstance(entry[1], (int, float)):
                            scores[tok] = float(entry[1])
                    elif isinstance(entry, str):
                        vocab[entry] = idx

        added = raw.get("added_tokens") if isinstance(raw, dict) else None
        if isinstance(added, list):
            for entry in added:
                if (
                    isinstance(entry, dict)
                    and isinstance(entry.get("content"), str)
                    and isinstance(entry.get("id"), int)
                ):
                    vocab[entry["content"]] = entry["id"]

        self.vocab: dict[str, int] = vocab
        self.scores: dict[str, float] = scores
        self._has_unigram_scores: bool = len(scores) > 0
        self._max_piece_len: int = max((len(k) for k in vocab.keys()), default=16)
        self.pad_token_id: int = self._find_special_id(("<pad>", "[PAD]", "<|pad|>"), 0)
        self.eos_token_id: int = self._find_special_id(("</s>", "<eos>", "[SEP]", "<|endoftext|>"), 1)
        self.unk_token_id: int = self._find_special_id(("<unk>", "[UNK]"), 0)

    def _find_special_id(self, candidates: tuple[str, ...], default: int) -> int:
        for tok in candidates:
            if tok in self.vocab:
                return int(self.vocab[tok])
        return default

    def _viterbi_subword(self, word: str) -> list[int]:
        """Optimal dynamic-programming SentencePiece/Unigram segmentation maximizing total log-probability."""
        if not word:
            return []
        sp_text = f"\u2581{word}"
        n = len(sp_text)
        neg_inf = float("-inf")
        best_score = [neg_inf] * (n + 1)
        back_pos = [-1] * (n + 1)
        back_id = [self.unk_token_id] * (n + 1)
        best_score[0] = 0.0

        unk_penalty = -20.0
        max_len = min(self._max_piece_len, n)

        for i in range(n):
            base = best_score[i]
            if base == neg_inf:
                continue
            matched_any = False
            limit = min(n, i + max_len)
            for j in range(i + 1, limit + 1):
                piece = sp_text[i:j]
                tid = self.vocab.get(piece)
                if tid is not None:
                    matched_any = True
                    sc = base + self.scores.get(piece, -10.0)
                    if sc > best_score[j]:
                        best_score[j] = sc
                        back_pos[j] = i
                        back_id[j] = tid
            if not matched_any:
                sc = base + unk_penalty
                if sc > best_score[i + 1]:
                    best_score[i + 1] = sc
                    back_pos[i + 1] = i
                    back_id[i + 1] = self.unk_token_id

        # Backtrack optimal token path
        out: list[int] = []
        cur = n
        while cur > 0 and back_pos[cur] >= 0:
            out.append(back_id[cur])
            cur = back_pos[cur]
        out.reverse()
        return out

    def _greedy_subword(self, word: str) -> list[int]:
        """Longest-prefix subword lookup supporting SentencePiece `▁` and WordPiece `##`."""
        ids: list[int] = []
        if not word:
            return ids
        # Try exact word with SentencePiece leading space marker first
        sp_word = f"\u2581{word}"
        if sp_word in self.vocab:
            return [self.vocab[sp_word]]
        if word in self.vocab:
            return [self.vocab[word]]

        pos = 0
        n = len(word)
        while pos < n:
            matched_id: Optional[int] = None
            matched_end = pos
            for end in range(n, pos, -1):
                piece = word[pos:end]
                candidates = (
                    (f"\u2581{piece}", piece) if pos == 0 else (piece, f"##{piece}")
                )
                for cand in candidates:
                    tid = self.vocab.get(cand)
                    if tid is not None:
                        matched_id = tid
                        matched_end = end
                        break
                if matched_id is not None:
                    break
            if matched_id is not None:
                ids.append(matched_id)
                pos = matched_end
            else:
                ids.append(self.unk_token_id)
                pos += 1
        return ids

    def encode_ids(self, text: str) -> list[int]:
        cleaned = _whitespace_clean(_basic_clean(text or "")).lower()
        if not cleaned:
            return []
        if self._rust_tokenizer is not None:
            try:
                enc = self._rust_tokenizer.encode(cleaned, add_special_tokens=False)
                return [int(x) for x in enc.ids]
            except Exception:
                pass
        tokens: list[int] = []
        for word in re.findall(r"[^\s]+", cleaned):
            if self._has_unigram_scores:
                tokens.extend(self._viterbi_subword(word))
            else:
                tokens.extend(self._greedy_subword(word))
        return tokens

    def encode(self, text: str, context_length: int = CONTEXT_LENGTH) -> np.ndarray:
        """Encodes `text` into an int64 NumPy array of shape `(1, context_length)`."""
        ctx_len = max(2, int(context_length))
        token_ids = self.encode_ids(text)
        max_body = max(0, ctx_len - 1)
        if len(token_ids) > max_body:
            token_ids = token_ids[:max_body]
        seq = [*token_ids, self.eos_token_id]
        arr = np.full((1, ctx_len), self.pad_token_id, dtype=np.int64)
        arr[0, : len(seq)] = seq
        return arr


class Siglip2TextEncoder(BaseTextEncoder):
    """Google SigLIP 2 Base Multilingual INT8 ONNX text encoder (768-D, 100+ languages)."""

    encoder_id = "siglip2-base-text-int8"
    display_name = "SigLIP 2 Base Multilingual Text (INT8)"
    language_mode = "multilingual-native"
    paired_vision_model = "siglip2-base-vision-int8.onnx"
    embedding_dim = 768

    MODEL_FILE = "siglip2-base-text-int8.onnx"
    TOKENIZER_FILE = "siglip2-tokenizer.json"

    _instances_lock = threading.Lock()
    _instances: weakref.WeakSet[Siglip2TextEncoder] = weakref.WeakSet()

    def __init__(self, models_dir: str = MODELS_DIR) -> None:
        super().__init__(models_dir=models_dir)
        self._lock = threading.Lock()
        self._session: Any = None
        self._input_name: Optional[str] = None
        self._output_index: int = 0
        self._tokenizer: Optional[SimpleJsonTokenizer] = None
        with self._instances_lock:
            self._instances.add(self)

    def _file_paths(self) -> tuple[str, str]:
        return (
            os.path.join(self.models_dir, self.MODEL_FILE),
            os.path.join(self.models_dir, self.TOKENIZER_FILE),
        )

    def is_ready(self) -> bool:
        model_p, tok_p = self._file_paths()
        return os.path.isfile(model_p) and os.path.isfile(tok_p)

    def _ensure_loaded(self) -> None:
        with self._lock:
            if self._session is not None and self._tokenizer is not None:
                return
            model_p, tok_p = self._file_paths()
            if not os.path.isfile(model_p):
                raise FileNotFoundError(f"SigLIP 2 text encoder model not found: {model_p}")
            if not os.path.isfile(tok_p):
                raise FileNotFoundError(f"SigLIP 2 tokenizer file not found: {tok_p}")

            import onnxruntime as ort  # type: ignore

            sess = ort.InferenceSession(model_p, providers=["CPUExecutionProvider"])
            inp = sess.get_inputs()[0]
            outputs = sess.get_outputs()
            out_idx = 0
            for idx, out in enumerate(outputs):
                name_l = out.name.lower()
                if "text_embeds" in name_l or "pooler_output" in name_l:
                    out_idx = idx
                    break

            self._tokenizer = SimpleJsonTokenizer(tok_p)
            self._session = sess
            self._input_name = inp.name
            self._output_index = out_idx

    def _run_text(self, text: str) -> np.ndarray:
        self._ensure_loaded()
        with self._lock:
            tokenizer = self._tokenizer
            session = self._session
            input_name = self._input_name
            output_index = self._output_index
        if tokenizer is None or session is None or input_name is None:
            raise RuntimeError("SigLIP 2 text encoder session is not initialized.")
        input_ids = tokenizer.encode(text)
        raw = session.run(None, {input_name: input_ids})[output_index]
        return _l2_normalize(np.asarray(raw, dtype=np.float32))

    def encode_query_with_meta(self, query: str) -> tuple[np.ndarray, dict[str, Any]]:
        raw_query = (query or "").strip()
        if not raw_query:
            raise ValueError("Search query must not be empty.")
        # SigLIP 2 is natively multilingual — encode directly without DE->EN dictionary rewriting
        vec = self._run_text(raw_query)
        meta = {
            "query": raw_query,
            "translated_query": raw_query,
            "was_translated": False,
            "encoder": self.encoder_id,
            "language_mode": self.language_mode,
        }
        self.last_query_info = dict(meta)
        return vec, meta

    def close(self) -> None:
        with self._lock:
            self._session = None
            self._tokenizer = None
            self._input_name = None


register_text_encoder(Siglip2TextEncoder.encoder_id, Siglip2TextEncoder)


def release_text_encoder() -> None:
    """Closes all live CLIP & SigLIP 2 text encoder sessions and triggers garbage collection."""
    with ClipTextEncoder._instances_lock:
        clip_instances = list(ClipTextEncoder._instances)
    for enc in clip_instances:
        try:
            enc.close()
        except Exception as e:
            logger.debug("Failed to close ClipTextEncoder session: %s", e)

    with Siglip2TextEncoder._instances_lock:
        siglip_instances = list(Siglip2TextEncoder._instances)
    for enc in siglip_instances:
        try:
            enc.close()
        except Exception as e:
            logger.debug("Failed to close Siglip2TextEncoder session: %s", e)

    gc.collect()


def is_text_search_ready(models_dir: str = MODELS_DIR) -> bool:
    """Returns True if both CLIP Vision and CLIP Text + Tokenizer files are installed."""
    vision_path = os.path.join(models_dir, ClipTextEncoder.paired_vision_model)
    if not os.path.isfile(vision_path):
        return False
    encoder = ClipTextEncoder(models_dir=models_dir)
    if not encoder.is_ready():
        return False
    try:
        import importlib.util

        return importlib.util.find_spec("onnxruntime") is not None
    except Exception:
        return False


def is_siglip2_ready(models_dir: str = MODELS_DIR) -> bool:
    """Returns True if SigLIP 2 Vision + Text + Tokenizer files and onnxruntime are available."""
    vision_path = os.path.join(models_dir, Siglip2TextEncoder.paired_vision_model)
    if not os.path.isfile(vision_path):
        return False
    encoder = Siglip2TextEncoder(models_dir=models_dir)
    if not encoder.is_ready():
        return False
    try:
        import importlib.util

        return importlib.util.find_spec("onnxruntime") is not None
    except Exception:
        return False


def get_semantic_encoder_info(
    preferred: str = "auto",
    models_dir: str = MODELS_DIR,
) -> dict[str, Any]:
    """Resolves the active semantic search encoder (`clip` vs `siglip2`) with safe fallback."""
    pref = (preferred or "auto").strip().lower()
    if pref not in ("auto", "clip", "siglip2"):
        pref = "auto"

    clip_ok = is_text_search_ready(models_dir=models_dir)
    siglip_ok = is_siglip2_ready(models_dir=models_dir)

    if pref == "siglip2" and siglip_ok:
        active = "siglip2"
    elif pref == "clip" and clip_ok:
        active = "clip"
    elif pref == "auto":
        if siglip_ok:
            active = "siglip2"
        elif clip_ok:
            active = "clip"
        else:
            active = "none"
    else:
        # Requested encoder not installed -> fall back cleanly
        if clip_ok:
            active = "clip"
        elif siglip_ok:
            active = "siglip2"
        else:
            active = "none"

    if active == "siglip2":
        active_model_id = "siglip2-base-multilingual"
        active_dim = Siglip2TextEncoder.embedding_dim
    elif active == "clip":
        active_model_id = "clip-vit-b32"
        active_dim = ClipTextEncoder.embedding_dim
    else:
        active_model_id = "clip-vit-b32"
        active_dim = ClipTextEncoder.embedding_dim

    return {
        "preferred": pref,
        "active": active,
        "clip_ready": clip_ok,
        "siglip2_ready": siglip_ok,
        "active_model_id": active_model_id,
        "active_dim": active_dim,
    }


# ---------------------------------------------------------------------------
# Hardcoded Allowlisted Model Catalog & Secure Model Manager
# ---------------------------------------------------------------------------

MODEL_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "id": "mobilenetv2-12",
        "name": "MobileNetV2 (Fast)",
        "kind": "vision",
        "core": True,
        "status": "available",
        "downloadable": True,
        "license": "Apache-2.0",
        "size_mb": 13.3,
        "language": None,
        "paired_vision_model": None,
        "description": "Fast lightweight visual embedding model (core default).",
        "files": (
            {
                "filename": "mobilenetv2-12.onnx",
                "url": "https://huggingface.co/onnxmodelzoo/mobilenetv2-12/resolve/main/mobilenetv2-12.onnx",
                "sha256": "c0c3f76d93fa3fd6580652a45618618a220fced18babf65774ed169de0432ad5",
            },
        ),
    },
    {
        "id": "dinov2-small-int8",
        "name": "DINOv2-Small (Visual / Crops)",
        "kind": "vision",
        "core": False,
        "status": "available",
        "downloadable": True,
        "license": "Apache-2.0",
        "size_mb": 23.3,
        "language": None,
        "paired_vision_model": None,
        "description": "Self-supervised vision transformer, strong on crops and edits.",
        "files": (
            {
                "filename": "dinov2-small-int8.onnx",
                "url": "https://huggingface.co/Xenova/dinov2-small/resolve/main/onnx/model_quantized.onnx",
                "sha256": "3afdc8bc63b50558d6e5770f5b799bb82455c2311183a2de43803f343a29d917",
            },
        ),
    },
    {
        "id": "clip-vit-b32-vision-int8",
        "name": "CLIP ViT-B/32 Vision (Semantic)",
        "kind": "vision",
        "core": False,
        "status": "available",
        "downloadable": True,
        "license": "MIT",
        "size_mb": 85.0,
        "language": None,
        "paired_vision_model": None,
        "description": "Semantic image encoder required for AI keyword search & semantic matching.",
        "files": (
            {
                "filename": "clip-vit-b32-vision-int8.onnx",
                "url": "https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/main/onnx/vision_model_quantized.onnx",
                "sha256": "583fd1110a514667812fee7d684952aaf82a99b959760c8d7dca7e0ab9839299",
            },
        ),
    },
    {
        "id": "clip-vit-b32-text-int8",
        "name": "CLIP ViT-B/32 Text (Keyword Search)",
        "kind": "text",
        "core": False,
        "status": "available",
        "downloadable": True,
        "license": "MIT",
        "size_mb": 62.8,
        "language": "EN + DE Dict",
        "paired_vision_model": "clip-vit-b32-vision-int8.onnx",
        "description": "Offline text encoder + BPE tokenizer for AI keyword photo search.",
        "files": (
            {
                "filename": "clip-vit-b32-text-int8.onnx",
                "url": "https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/main/onnx/text_model_quantized.onnx",
                "sha256": "73baab855d406190da9faa498cfedf65f15cf309f4cc7385b7b032e6d08e5c3a",
            },
            {
                "filename": "clip-vit-b32-vocab.json",
                "url": "https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/main/vocab.json",
                "sha256": "5047b556ce86ccaf6aa22b3ffccfc52d391ea4accdab9c2f2407da5b742d4363",
            },
            {
                "filename": "clip-vit-b32-merges.txt",
                "url": "https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/main/merges.txt",
                "sha256": "9fd691f7c8039210e0fced15865466c65820d09b63988b0174bfe25de299051a",
            },
        ),
    },
    {
        "id": "face-culling-onnx",
        "name": "Face & Eye-Focus Culling (YuNet + MediaPipe)",
        "kind": "face",
        "core": False,
        "status": "available",
        "downloadable": True,
        "license": "MIT / Apache-2.0",
        "size_mb": 4.9,
        "language": None,
        "paired_vision_model": None,
        "description": "Offline face detection (YuNet) & 478-point eye landmark analysis (MediaPipe) for blink detection and eye-focus culling.",
        "files": (
            {
                "filename": "face_detection_yunet_2023mar.onnx",
                "url": "https://huggingface.co/opencv/face_detection_yunet/resolve/main/face_detection_yunet_2023mar.onnx",
                "sha256": "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
            },
            {
                "filename": "face_landmark_256.onnx",
                "url": "https://huggingface.co/senty-au/face_landmarks_detector-ONNX/resolve/main/onnx/model.onnx",
                "sha256": "7d6e82dee82a1dca5fbddb282b3cc74571833a530de317fc22ae325c3358beeb",
            },
        ),
    },
    {
        "id": "face-identity-sface",
        "name": "Face Identity Clustering (SFace)",
        "kind": "face",
        "core": False,
        "status": "available",
        "downloadable": True,
        "license": "Apache-2.0",
        "size_mb": 38.7,
        "language": None,
        "paired_vision_model": None,
        "description": "100% offline face identity recognition (OpenCV SFace) for local person clustering, Priority-Person culling, and dupfinder|person tags.",
        "files": (
            {
                "filename": "face_recognition_sface_2021dec.onnx",
                "url": "https://huggingface.co/opencv/face_recognition_sface/resolve/main/face_recognition_sface_2021dec.onnx",
                "sha256": "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
            },
        ),
    },
    {
        "id": "world-map-geojson",
        "name": "World Map Vector Pack (Natural Earth 110m)",
        "kind": "map",
        "core": False,
        "downloadable": True,
        "license": "Public Domain (Natural Earth)",
        "size_mb": 0.8,
        "language": None,
        "paired_vision_model": None,
        "description": "Public-domain Natural Earth country outlines & coastlines for crisp 100% offline World Map rendering (~0.8 MB).",
        "files": (
            {
                "filename": "world_countries_110m.geojson",
                "url": "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_110m_admin_0_countries.geojson",
                "sha256": "6866c877d39cba9c357620878839b336d569f8c662d3cfab4cb1dbe2d39c977f",
            },
        ),
    },
    {
        "id": "siglip2-base-multilingual",
        "name": "SigLIP 2 Base Multilingual (DE/EN/100+)",
        "kind": "multilingual",
        "core": False,
        "status": "available",
        "downloadable": True,
        "license": "Apache-2.0",
        "size_mb": 393.2,
        "language": "Multilingual (DE/EN/100+)",
        "paired_vision_model": "siglip2-base-vision-int8.onnx",
        "description": "Optional native multilingual vision+text pack (768-D, Google SigLIP 2, Apache-2.0) stored in a separate model-isolated vector index.",
        "files": (
            {
                "filename": "siglip2-base-vision-int8.onnx",
                "url": "https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX/resolve/dedd1e35000301332db9d8d769b3c0f9d5af72ad/onnx/vision_model_int8.onnx",
                "sha256": "0dd31785a2713f1113ef2272472165c69d580473dae38d7b47568ac587795e70",
            },
            {
                "filename": "siglip2-base-text-int8.onnx",
                "url": "https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX/resolve/dedd1e35000301332db9d8d769b3c0f9d5af72ad/onnx/text_model_int8.onnx",
                "sha256": "3a0603d3a00c05a80a6ded4743c16aaac7b1e62cdcc7e362e7ce418659b96400",
            },
            {
                "filename": "siglip2-tokenizer.json",
                "url": "https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX/resolve/dedd1e35000301332db9d8d769b3c0f9d5af72ad/tokenizer.json",
                "sha256": "cb9140fae3ac5122c972d37adf83e1248471a38147ad76f8215c8872c6fd8322",
            },
        ),
    },
)

_MODEL_CATALOG_BY_ID: dict[str, dict[str, Any]] = {
    entry["id"]: entry for entry in MODEL_CATALOG
}


def _safe_model_target(models_dir: str, filename: str) -> str:
    """Resolves `filename` strictly inside `models_dir` and guards against path traversal."""
    if (
        not isinstance(filename, str)
        or not filename
        or "\x00" in filename
        or "/" in filename
        or "\\" in filename
        or ".." in filename
        or os.path.basename(filename) != filename
    ):
        raise ValueError(f"Invalid catalog filename: {filename!r}")
    real_dir = os.path.realpath(models_dir)
    target = os.path.join(real_dir, filename)
    real_target = os.path.realpath(target)
    if os.path.commonpath([real_dir, real_target]) != real_dir:
        raise ValueError(f"Path traversal blocked for {filename!r}")
    return real_target


def get_model_catalog(models_dir: str = MODELS_DIR) -> list[dict[str, Any]]:
    """Returns the full allowlisted model catalog enriched with local installation status."""
    out: list[dict[str, Any]] = []
    for entry in MODEL_CATALOG:
        files_spec = entry.get("files") or ()
        installed_bytes = 0
        installed_files = 0
        total_files = len(files_spec)

        if total_files > 0 and models_dir and os.path.isdir(models_dir):
            for fspec in files_spec:
                try:
                    fpath = _safe_model_target(models_dir, fspec["filename"])
                    if os.path.isfile(fpath):
                        installed_files += 1
                        installed_bytes += os.path.getsize(fpath)
                except (OSError, ValueError):
                    continue

        installed = total_files > 0 and installed_files == total_files
        disk_mb = round(installed_bytes / (1024 * 1024), 2) if installed else 0.0
        out.append(
            {
                "id": entry["id"],
                "name": entry["name"],
                "kind": entry["kind"],
                "core": bool(entry.get("core", False)),
                "status": entry.get("status", "available"),
                "downloadable": bool(entry.get("downloadable", False)),
                "license": entry["license"],
                "size_mb": float(entry["size_mb"]),
                "installed": installed,
                "installed_size_mb": disk_mb,
                "language": entry.get("language"),
                "paired_vision_model": entry.get("paired_vision_model"),
                "description": entry.get("description", ""),
                "files": [fspec["filename"] for fspec in files_spec],
            }
        )
    return out


def _https_download_to_file(
    url: str,
    part_path: str,
    expected_sha256: str,
    on_chunk: Optional[Callable[[int, int], None]] = None,
    timeout: float = 30.0,
    max_redirects: int = 5,
) -> int:
    """Streams an `https://` URL to `part_path`, verifying SHA-256 on the fly."""
    if not isinstance(url, str) or not url.startswith("https://"):
        raise ValueError("Only https:// URLs from MODEL_CATALOG are allowed.")

    ssl_ctx = ssl.create_default_context()
    current_url = url

    for _redirect in range(max_redirects + 1):
        parsed = urlsplit(current_url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError(f"Blocked non-HTTPS URL: {current_url}")
        port = parsed.port or 443
        path_query = parsed.path or "/"
        if parsed.query:
            path_query = f"{path_query}?{parsed.query}"

        conn = http.client.HTTPSConnection(
            parsed.hostname, port=port, timeout=timeout, context=ssl_ctx
        )
        try:
            conn.request(
                "GET",
                path_query,
                headers={"User-Agent": f"GlassBoxPhoto-ModelManager/{APP_VERSION}"},
            )
            resp = conn.getresponse()
            if resp.status in (301, 302, 303, 307, 308):
                loc = resp.getheader("Location")
                resp.read()
                if not loc:
                    raise RuntimeError(f"Redirect without Location header (HTTP {resp.status})")
                if loc.startswith("/"):
                    loc = f"https://{parsed.netloc}{loc}"
                if not loc.startswith("https://"):
                    raise ValueError(f"Blocked redirect to non-HTTPS URL: {loc}")
                current_url = loc
                continue

            if resp.status != 200:
                raise RuntimeError(f"HTTP {resp.status} while downloading {parsed.path}")

            total_header = resp.getheader("Content-Length")
            total_bytes = int(total_header) if (total_header and total_header.isdigit()) else 0
            hasher = hashlib.sha256()
            written = 0
            with open(part_path, "wb") as out_f:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    out_f.write(chunk)
                    hasher.update(chunk)
                    written += len(chunk)
                    if on_chunk is not None:
                        on_chunk(written, total_bytes)

            actual_sha = hasher.hexdigest().lower()
            if expected_sha256 and actual_sha != expected_sha256.lower():
                raise ValueError(
                    f"SHA-256 mismatch for {os.path.basename(part_path)}: "
                    f"expected {expected_sha256}, got {actual_sha}"
                )
            return written
        finally:
            conn.close()

    raise RuntimeError("Too many HTTPS redirects while downloading model.")


def download_catalog_model(
    model_id: str,
    models_dir: str = MODELS_DIR,
    progress_cb: Optional[Callable[[int, int, str], None]] = None,
) -> dict[str, Any]:
    """Downloads an allowlisted model from `MODEL_CATALOG` with SHA-256 verification and atomic replace."""
    entry = _MODEL_CATALOG_BY_ID.get(model_id)
    if entry is None:
        raise ValueError(f"Unknown model_id: {model_id!r}")
    if not entry.get("downloadable") or not entry.get("files"):
        raise ValueError(f"Model {model_id!r} is not currently downloadable.")

    os.makedirs(models_dir, exist_ok=True)
    files_spec = entry["files"]
    total_files = len(files_spec)
    downloaded_files: list[str] = []

    for idx, fspec in enumerate(files_spec):
        fname = fspec["filename"]
        url = fspec["url"]
        expected_sha = fspec.get("sha256", "")
        if not isinstance(url, str) or not url.startswith("https://"):
            raise ValueError(f"Invalid non-HTTPS catalog URL for {fname}")

        target_path = _safe_model_target(models_dir, fname)
        part_path = f"{target_path}.part"

        if progress_cb is not None:
            progress_cb(idx, total_files, fname)

        try:
            _https_download_to_file(
                url=url,
                part_path=part_path,
                expected_sha256=expected_sha,
            )
            os.replace(part_path, target_path)
            downloaded_files.append(fname)
        except Exception:
            if os.path.exists(part_path):
                try:
                    os.remove(part_path)
                except OSError:
                    pass
            raise

        if progress_cb is not None:
            progress_cb(idx + 1, total_files, fname)

    return {
        "ok": True,
        "model_id": model_id,
        "files": downloaded_files,
    }


def delete_catalog_model(
    model_id: str,
    models_dir: str = MODELS_DIR,
) -> dict[str, Any]:
    """Deletes an optional catalog model from `models_dir`. Protects core models (mobilenetv2-12)."""
    entry = _MODEL_CATALOG_BY_ID.get(model_id)
    if entry is None:
        raise ValueError(f"Unknown model_id: {model_id!r}")
    if entry.get("core") or model_id == "mobilenetv2-12":
        raise ValueError("Core model 'mobilenetv2-12' cannot be deleted.")

    deleted_files: list[str] = []
    if models_dir and os.path.isdir(models_dir):
        for fspec in entry.get("files") or ():
            fname = fspec["filename"]
            target_path = _safe_model_target(models_dir, fname)
            if os.path.isfile(target_path):
                os.remove(target_path)
                deleted_files.append(fname)

    return {
        "ok": True,
        "model_id": model_id,
        "deleted_files": deleted_files,
    }


__all__ = [
    "BaseTextEncoder",
    "ClipBPETokenizer",
    "ClipTextEncoder",
    "DE_TO_EN_PHOTO_TERMS",
    "MODEL_CATALOG",
    "SENSITIVITY_THRESHOLDS",
    "Siglip2TextEncoder",
    "SimpleJsonTokenizer",
    "TEXT_ENCODER_REGISTRY",
    "calibrate_clip_score",
    "calibrate_siglip2_score",
    "delete_catalog_model",
    "download_catalog_model",
    "get_model_catalog",
    "get_semantic_encoder_info",
    "get_text_encoder",
    "is_siglip2_ready",
    "is_text_search_ready",
    "normalize_sensitivity",
    "parse_compound_query",
    "register_text_encoder",
    "release_text_encoder",
    "score_compound_query_embeddings",
    "translate_query_de_to_en",
]
