"""Core GTA VI story save editors: Money, Ammo, World (Clock/Health/Armour), Stats & Save Browser.

All edits mutate JSAV sections in-place (preserving exact JSON formatting) and validate
before and after writing so saves stay clean and game-safe.
"""

from __future__ import annotations

import calendar
import json
from typing import Any, Dict, List, Optional, Tuple

from .jsav import JsavArchive, JsavError, format_float_token, json_get_raw, json_set_array_items, json_set_raw


def joaat(name: str) -> int:
    """Unsigned Jenkins one-at-a-time hash used for GTA VI item, slot, and stat names."""
    h = 0
    for b in name.encode("ascii"):
        h = (h + b) & 0xFFFFFFFF
        h = (h + (h << 10)) & 0xFFFFFFFF
        h ^= h >> 6
    h = (h + (h << 3)) & 0xFFFFFFFF
    h ^= h >> 11
    return (h + (h << 15)) & 0xFFFFFFFF


# ---------------------------------------------------------------------------
# GTA VI Section Hashes & Field Keys
# ---------------------------------------------------------------------------

CODE_ROOT = "$0x7a47cb05"
SCRIPT_ROOT = "$0x24d043f2"

SEC_INV = 0xD3F59A5E
SEC_STATS = 0x0635CBD9
SEC_LEDGER = 0x6296C122
SEC_SIMPLE = 0x765FB4E3
SEC_PERSIST = 0x5399D3F4
SEC_SPAWN = 0xEC2A7CE9
SEC_PED = 0xE528FE31
SEC_LOOKS = 0x9653B39D
SEC_SKILLS = 0x4A2E7C11
SEC_GARAGE = 0x8F1C3D22
SEC_CHEATS = 0x7C9E2B44
SEC_PREMIUM = 0x9D4A1F77

KNOWN_SECTIONS: Dict[int, str] = {
    SEC_INV: "Inventories (Money, Ammo, Gear)",
    SEC_STATS: "Player Stats",
    SEC_LEDGER: "BuckMe Bank Ledgers",
    SEC_SIMPLE: "Simple Variables (Clock)",
    SEC_PERSIST: "Persistence (Clock Mirror)",
    SEC_SPAWN: "Script Initial Spawn",
    SEC_PED: "Player Ped (Health)",
    SEC_LOOKS: "Character Looks & Armour",
    SEC_SKILLS: "Character Skills & Capacity Bars",
    SEC_GARAGE: "Garage Vehicles & Plates",
    SEC_CHEATS: "Story Cheat Unlocks",
    SEC_PREMIUM: "Damo's Premium Mod Overrides",
}

def _ped_hex(internal_name: str) -> str:
    return f"0x{joaat(internal_name):08x}"


# (id, display_name, category, hex_hash)
PREMIUM_CHARACTER_MODELS: Tuple[Tuple[str, str, str, str], ...] = (
    # Custom / Fun
    ("red_hulk", "Red Hulk", "Custom / Fun", "0x7b204199"),
    ("skunk_ape", "Skunk Ape (Leonida Bigfoot)", "Custom / Fun", _ped_hex("ig_skunkape")),
    ("alien", "Space Alien Suit", "Custom / Fun", _ped_hex("s_m_m_movalien_01")),
    ("astronaut", "Astronaut", "Custom / Fun", _ped_hex("s_m_m_movspace_01")),
    ("mascot", "Leonida Flamingo Mascot", "Custom / Fun", _ped_hex("s_m_y_mascot_01")),
    ("clown", "Vice City Clown", "Custom / Fun", _ped_hex("s_m_y_clown_01")),
    ("mime", "Street Mime", "Custom / Fun", _ped_hex("s_m_y_mime")),
    ("pogo", "Pogo the Space Monkey", "Custom / Fun", _ped_hex("u_m_y_pogo_01")),
    ("imporage", "Impotent Rage Superhero", "Custom / Fun", _ped_hex("u_m_y_imporage")),
    ("rsranger", "Republican Space Ranger", "Custom / Fun", _ped_hex("u_m_y_rsranger_01")),
    ("zombie", "Leonida Zombie", "Custom / Fun", _ped_hex("u_m_y_zombie_01")),

    # Main & Story Characters
    ("lucia", "Lucia Caminos (player_story000_00)", "Main & Story", "0xe472b687"),
    ("jason", "Jason Duval (player_story000_01)", "Main & Story", "0xae2449ef"),
    ("mandy", "Mandy (cs_mandy)", "Main & Story", "0xd7c0cdff"),
    ("vicki", "Vicki (cs_vicki)", "Main & Story", "0x13ee48c8"),
    ("raul", "Raul Bautista (cs_raul)", "Main & Story", "0xdf66ba2a"),
    ("boobie", "Boobie Ike (cs_boobie)", "Main & Story", "0xefee440d"),
    ("cal", "Cal Hampton (cs_cal)", "Main & Story", "0xd38424da"),
    ("drequan", "Dre'Quan Priest (cs_drequan)", "Main & Story", "0x5970d63b"),
    ("brian", "Brian Heder (cs_brian)", "Main & Story", "0x6552c5ce"),
    ("valentina", "Valentina (cs_valentina)", "Main & Story", _ped_hex("cs_valentina")),
    ("andrea", "Andrea (cs_andrea)", "Main & Story", _ped_hex("cs_andrea")),
    ("andy", "Andy (cs_andy)", "Main & Story", _ped_hex("cs_andy")),
    ("annabelle", "Annabelle (cs_annabelle)", "Main & Story", _ped_hex("cs_annabelle")),
    ("celine", "Celine (cs_celine)", "Main & Story", _ped_hex("cs_celine")),
    ("andres", "Andrés (cs_andres)", "Main & Story", _ped_hex("cs_andres")),
    ("dwnply", "DWNPLY (cs_dwnply)", "Main & Story", _ped_hex("cs_dwnply")),
    ("older_jason", "Older Jason (cs_olderjason)", "Main & Story", _ped_hex("cs_olderjason")),
    ("tyrone", "Tyrone (cs_tyrone)", "Main & Story", _ped_hex("cs_tyrone")),
    ("randy", "Randy (cs_randy)", "Main & Story", _ped_hex("cs_randy")),
    ("donnie", "Donnie (cs_donnie)", "Main & Story", _ped_hex("cs_donnie")),
    ("abe", "Abe Gonzalez (cs_abe)", "Main & Story", _ped_hex("cs_abe")),
    ("santino", "Santino — Hotel Concierge (cs_santino)", "Main & Story", _ped_hex("cs_santino")),
    ("sexyy_red", "Sexyy Red (cs_sexyyred)", "Main & Story", _ped_hex("cs_sexyyred")),
    ("bae_luxe", "Bae-Luxe — Real Dimez (cs_baeluxe)", "Main & Story", _ped_hex("cs_baeluxe")),
    ("roxy", "Roxy — Real Dimez (cs_roxy)", "Main & Story", _ped_hex("cs_roxy")),
    ("lori_heder", "Lori Heder (cs_loriheder)", "Main & Story", _ped_hex("cs_loriheder")),
    ("mami", "Lucia's Mother — Mami (cs_mami)", "Main & Story", _ped_hex("cs_mami")),
    ("prison_guard", "Leonida Penitentiary Guard (cs_prisonguard)", "Main & Story", _ped_hex("cs_prisonguard")),

    # Strangers & Freaks NPCs
    ("kirk", "Kirk — Skunk Ape Hunter (ig_kirk)", "Strangers & Freaks", _ped_hex("ig_kirk")),
    ("papa_audacity", "Papa Audacity — Crypto Stuntman (ig_papaaudacity)", "Strangers & Freaks", _ped_hex("ig_papaaudacity")),
    ("kyle_mckittrick", "Kyle McKittrick — Strawberry Farmer (ig_kylemckittrick)", "Strangers & Freaks", _ped_hex("ig_kylemckittrick")),
    ("yago", "Yago Jiménez — Street Racer (ig_yago)", "Strangers & Freaks", _ped_hex("ig_yago")),
    ("kenton", "Kenton — Keys Treasure Diver (ig_kenton)", "Strangers & Freaks", _ped_hex("ig_kenton")),
    ("bret", "Bret — Target Decks Contact (ig_bret)", "Strangers & Freaks", _ped_hex("ig_bret")),
    ("dumpster_lawyer", "Dumpster Lawyer (ig_dumpsterlawyer)", "Strangers & Freaks", _ped_hex("ig_dumpsterlawyer")),
    ("pg_investigator", "Port Gellhorn Investigator (ig_pginvestigator)", "Strangers & Freaks", _ped_hex("ig_pginvestigator")),
    ("arnold", "Arnold (ig_arnold)", "Strangers & Freaks", _ped_hex("ig_arnold")),
    ("moses", "Moses (ig_moses)", "Strangers & Freaks", _ped_hex("ig_moses")),
    ("monty", "Monty (ig_monty)", "Strangers & Freaks", _ped_hex("ig_monty")),
    ("charles", "Charles — Kitty Litter Lead (ig_charles)", "Strangers & Freaks", _ped_hex("ig_charles")),
    ("swamp_preacher", "Grassrivers Swamp Preacher (ig_swamppreacher)", "Strangers & Freaks", _ped_hex("ig_swamppreacher")),
    ("alligator_wrangler", "Gator Wrangler (ig_gatorwrangler)", "Strangers & Freaks", _ped_hex("ig_gatorwrangler")),
    ("influencer_vc", "Vice Beach Influencer (ig_vcinfluencer)", "Strangers & Freaks", _ped_hex("ig_vcinfluencer")),
    ("mud_club_host", "Thrillbilly Mud Club Host (ig_mudclubhost)", "Strangers & Freaks", _ped_hex("ig_mudclubhost")),
    ("ufo_spotter", "Leonida UFO Spotter (ig_ufospotter)", "Strangers & Freaks", _ped_hex("ig_ufospotter")),

    # Law Enforcement, Military & Emergency
    ("vcpd_officer", "Vice-Dale Police Officer", "Law & Military", _ped_hex("s_m_y_cop_01")),
    ("vcpd_female", "Vice-Dale Female Officer", "Law & Military", _ped_hex("s_f_y_cop_01")),
    ("sheriff", "Leonida County Sheriff", "Law & Military", _ped_hex("s_m_y_sheriff_01")),
    ("sheriff_female", "Leonida Female Sheriff", "Law & Military", _ped_hex("s_f_y_sheriff_01")),
    ("highway_patrol", "Leonida Highway Patrol", "Law & Military", _ped_hex("s_m_y_hwaycop_01")),
    ("swat_tac", "Tactical SWAT Operator", "Law & Military", _ped_hex("s_m_y_swat_01")),
    ("fib_agent", "Federal Agent (FIB)", "Law & Military", _ped_hex("s_m_m_fibsec_01")),
    ("cia_agent", "IAA / Intelligence Agent", "Law & Military", _ped_hex("s_m_m_ciasec_01")),
    ("marine", "US Marine Soldier", "Law & Military", _ped_hex("s_m_y_marine_01")),
    ("marine_heavy", "Heavy Armored Soldier", "Law & Military", _ped_hex("s_m_y_marine_03")),
    ("blackops", "Black Ops Spec-Ops", "Law & Military", _ped_hex("s_m_y_blackops_01")),
    ("coast_guard", "Leonida Coast Guard", "Law & Military", _ped_hex("s_m_y_uscg_01")),
    ("ranger", "National Park Ranger", "Law & Military", _ped_hex("s_m_y_ranger_01")),
    ("paramedic", "Vice Beach Paramedic", "Law & Military", _ped_hex("s_m_m_paramedic_01")),
    ("fireman", "Leonida Firefighter", "Law & Military", _ped_hex("s_m_y_fireman_01")),
    ("lifeguard", "Vice Beach Lifeguard (Male)", "Law & Military", _ped_hex("s_m_y_baywatch_01")),
    ("lifeguard_f", "Vice Beach Lifeguard (Female)", "Law & Military", _ped_hex("s_f_y_baywatch_01")),

    # Gangs & Underworld
    ("cartel_boss", "Cartel Boss", "Gangs & Underworld", _ped_hex("g_m_m_mexboss_01")),
    ("cartel_enforcer", "Cartel Enforcer", "Gangs & Underworld", _ped_hex("g_m_y_mexgoon_01")),
    ("biker_boss", "Outlaw Biker Boss", "Gangs & Underworld", _ped_hex("g_m_y_lost_01")),
    ("biker_f", "Outlaw Biker (Female)", "Gangs & Underworld", _ped_hex("g_f_y_lost_01")),
    ("street_gang_1", "Vice City Street Gangster", "Gangs & Underworld", _ped_hex("g_m_y_ballaeast_01")),
    ("street_gang_2", "Little Cuba Crew Member", "Gangs & Underworld", _ped_hex("g_m_y_salvagoon_01")),
    ("mob_hitman", "Vice City Mob Hitman", "Gangs & Underworld", _ped_hex("g_m_m_armboss_01")),
    ("mercenary", "Private Mercenary", "Gangs & Underworld", _ped_hex("s_m_y_blackops_02")),
    ("prisoner", "Leonida Inmate (Orange Jumpsuit)", "Gangs & Underworld", _ped_hex("s_m_y_prisoner_01")),
    ("prisoner_musc", "Muscular Inmate", "Gangs & Underworld", _ped_hex("s_m_y_prismuscl_01")),

    # Leonida & Vice City Locals / Jobs
    ("beach_vip_f", "Vice Beach VIP (Female)", "Leonida NPCs", _ped_hex("a_f_y_beach_01")),
    ("beach_vip_m", "Vice Beach Surfer (Male)", "Leonida NPCs", _ped_hex("a_m_y_beach_01")),
    ("club_vip_f", "Nightclub VIP (Female)", "Leonida NPCs", _ped_hex("a_f_y_clubcust_01")),
    ("club_bouncer", "Nightclub Bouncer", "Leonida NPCs", _ped_hex("s_m_m_bouncer_01")),
    ("dj_vice", "Vice City Club DJ", "Leonida NPCs", _ped_hex("s_m_y_clubbar_01")),
    ("security_guard", "Security Guard", "Leonida NPCs", _ped_hex("s_m_m_security_01")),
    ("armored_truck", "Gruppe Sechs Armored Guard", "Leonida NPCs", _ped_hex("s_m_m_armoured_01")),
    ("pilot", "VCIA Airline Pilot", "Leonida NPCs", _ped_hex("s_m_m_pilot_01")),
    ("mechanic", "Mod Shop Mechanic", "Leonida NPCs", _ped_hex("s_m_y_xmech_01")),
    ("doctor", "Hospital Surgeon", "Leonida NPCs", _ped_hex("s_m_m_doctor_01")),
    ("scientist", "Lab Scientist", "Leonida NPCs", _ped_hex("s_m_m_scientist_01")),
    ("business_m", "Downtown CEO (Male)", "Leonida NPCs", _ped_hex("a_m_y_business_01")),
    ("business_f", "Downtown Executive (Female)", "Leonida NPCs", _ped_hex("a_f_y_business_01")),
    ("swamp_local", "Grassrivers Airboat Local", "Leonida NPCs", _ped_hex("a_m_m_hillbilly_01")),
    ("golfer", "Vice Country Club Golfer", "Leonida NPCs", _ped_hex("a_m_y_golfer_01")),
    ("skater", "Vice Beach Skater", "Leonida NPCs", _ped_hex("a_m_y_skater_01")),
    ("fitness_f", "Beach Gym Athlete (Female)", "Leonida NPCs", _ped_hex("a_f_y_fitness_01")),
    ("bodybuilder", "Muscle Beach Bodybuilder", "Leonida NPCs", _ped_hex("a_m_y_musclbeac_01")),
    ("tourist", "Leonida Tourist", "Leonida NPCs", _ped_hex("a_m_m_tourist_01")),

    # Wildlife & Animals (Experimental)
    ("alligator", "Leonida Alligator", "Wildlife & Animals", _ped_hex("a_c_alligator")),
    ("flamingo", "Pink Flamingo", "Wildlife & Animals", _ped_hex("a_c_flamingo")),
    ("shark", "Tiger Shark", "Wildlife & Animals", _ped_hex("a_c_sharktiger")),
    ("panther", "Leonida Panther", "Wildlife & Animals", _ped_hex("a_c_mtlion")),
    ("rottweiler", "Chop / Rottweiler", "Wildlife & Animals", _ped_hex("a_c_rottweiler")),
    ("husky", "Husky Dog", "Wildlife & Animals", _ped_hex("a_c_husky")),
    ("boar", "Wild Boar", "Wildlife & Animals", _ped_hex("a_c_boar")),
    ("deer", "White-Tailed Deer", "Wildlife & Animals", _ped_hex("a_c_deer")),
    ("pelican", "Vice Beach Pelican", "Wildlife & Animals", _ped_hex("a_c_pelican")),
)

PREMIUM_OBJECT_SWAPS: Tuple[Tuple[str, str, str], ...] = (
    ("prop_ufo", "Flying UFO Saucer", "0x44f01901"),
    ("prop_flamingo", "Giant Neon Flamingo", "0x44f01902"),
    ("prop_hotdog", "Vice Beach Hotdog Cart", "0x44f01903"),
    ("prop_cart", "Supermarket Shopping Cart", "0x44f01904"),
    ("prop_dumpster", "Green Alley Dumpster", "0x44f01905"),
    ("prop_vending", "Sprunk Vending Machine", "0x44f01906"),
    ("prop_cone", "Giant Traffic Cone", "0x44f01907"),
    ("prop_safe", "BuckMe Gold Vault Safe", "0x44f01908"),
    ("prop_boat", "Police Patrol Boat", "0x44f01909"),
    ("prop_jetski", "Neon Jet Ski", "0x44f0190a"),
    ("prop_palm", "Leonida Palm Tree", "0x44f0190b"),
    ("prop_toilet", "Golden Toilet", "0x44f0190c"),
)

# (id, display_name, region, x, y, z)
PREMIUM_TELEPORT_PRESETS: Tuple[Tuple[str, str, str, float, float, float], ...] = (
    ("real_midtown", "Midtown Vice City (Verified Save #15)", "Verified Real Save", -1027.199219, -204.461548, 2.974643),
    ("real_south_keys", "South Vice / Waterfront (Verified Save #1)", "Verified Real Save", -1856.380737, -2391.760742, 4.993859),
    ("vice_beach", "Vice Beach Boardwalk", "Vice City", 1420.0, -1850.0, 6.5),
    ("ocean_drive", "Ocean Beach Neon Strip", "Vice City", 1285.0, -1620.0, 5.5),
    ("vc_downtown", "Downtown Vice City Skyline", "Vice City", 450.0, -950.0, 18.0),
    ("vcia_airport", "Vice City International Airport (VCIA)", "Vice City", -1450.0, -2450.0, 14.0),
    ("vice_port", "Vice City Shipping Port", "Vice City", 620.0, -2680.0, 8.0),
    ("leonida_keys", "Leonida Keys Island Bridge", "Leonida Keys", -2350.0, -3950.0, 7.5),
    ("grassrivers", "Grassrivers Wetlands Airboat Dock", "Grassrivers", -2100.0, 650.0, 4.0),
    ("port_gellhorn", "Port Gellhorn Pawn & Motel", "Port Gellhorn", -3120.0, -480.0, 11.0),
    ("ambrosia", "Ambrosia Industrial Refinery", "Ambrosia", -1200.0, 1850.0, 22.0),
    ("mount_kalaga", "Mount Kalaga Summit", "Mount Kalaga", -450.0, 3650.0, 340.0),
    ("penitentiary", "Leonida State Penitentiary", "Leonida County", -2650.0, 2240.0, 19.0),
    ("sky_drop_vc", "Sky Drop Above Vice City (+400m)", "Skydive", -1027.20, -204.46, 405.0),
)

K_PED_POS = "$0x0c928991"
SPAWN_POS = "$0x2118c848"

UNLIMITED_ITEM_QTY = 999_999_999
ITEM_ZOMBIX_HASHES = {
    joaat("zombix"),
    joaat("consumable_zombix"),
    joaat("item_zombix"),
    joaat("zombix_pills"),
    joaat("consumable_zombix_pills"),
}
ITEM_ADRENALINE_HASHES = {
    joaat("adrenaline"),
    joaat("consumable_adrenaline"),
    joaat("item_adrenaline"),
    joaat("adrenaline_shot"),
    joaat("consumable_adrenaline_shot"),
}

PREMIUM_GUN_ATTACHMENTS: Tuple[str, ...] = (
    "Suppressor / Silencer",
    "Extended Magazine",
    "Drum Magazine",
    "Tactical Foregrip",
    "Angled Grip",
    "Holographic Sight",
    "Red Dot Optic",
    "Thermal Scope",
    "Long-Range Sniper Scope",
    "Tactical Flashlight",
    "Laser Sight",
    "Muzzle Brake & Compensator",
    "Heavy / Rifled Barrel",
    "Luxury Gold, Platinum & Vice Finishes",
)

PREMIUM_CLOTHING_CATEGORIES: Tuple[str, ...] = (
    "All Story & Safehouse Outfits",
    "Vice Beach & Streetwear",
    "Designer Suits & Formalwear",
    "Tactical, Heist & Armor Gear",
    "Hats, Helmets & Masks",
    "Sunglasses, Watches & Chains",
    "Shoes, Sneakers & Boots",
    "Hairstyles & Tattoos",
)

PREMIUM_GAME_ITEM_CATEGORIES: Tuple[str, ...] = (
    "All Story Firearms & Melee Weapons",
    "All Gun Attachments & Optics",
    "All Throwables & Explosives",
    "All Meds, Zombix & Adrenaline",
    "All Tools, Lockpicks & Heist Gear",
    "All Collectibles & Special Items",
)

STORY_CHEATS: Tuple[Tuple[str, str, str], ...] = (
    ("invincibility", "Invincibility (5 Min)", "Player"),
    ("max_health_armour", "Max Health & Armour", "Player"),
    ("super_jump", "Super Jump", "Player"),
    ("fast_run", "Fast Run", "Player"),
    ("fast_swim", "Fast Swim", "Player"),
    ("recharge_ability", "Recharge Special Ability", "Player"),
    ("lower_wanted", "Lower Wanted Level", "Wanted"),
    ("raise_wanted", "Raise Wanted Level", "Wanted"),
    ("all_weapons", "Give Weapons & Ammo", "Combat"),
    ("explosive_ammo", "Explosive Rounds", "Combat"),
    ("flaming_ammo", "Flaming Bullets", "Combat"),
    ("explosive_melee", "Explosive Melee Attacks", "Combat"),
    ("slow_mo_aim", "Slow-Motion Aim", "Combat"),
    ("change_weather", "Cycle Leonida Weather", "World"),
    ("moon_gravity", "Moon Gravity", "World"),
    ("slippery_cars", "Slidey Cars", "Vehicles"),
    ("spawn_comet", "Spawn Comet S2", "Vehicles"),
    ("spawn_buzzard", "Spawn Attack Helicopter", "Vehicles"),
)

PLATE_STYLES: Tuple[str, ...] = (
    "Leonida Standard",
    "Vice Beach Sunset",
    "Midnight Black",
    "Gold VIP",
    "Everglades Park",
    "Vice-Dale Police",
)

# Inventory keys
K_INVS = "$0x789bdd41"
K_MAIN = "$0xfc8f2620"
K_GUID = "$0xb4bfeab1"
K_PARENT = "$0xc5730137"
K_ITEM = "$0xbe8e255c"
K_SLOT = "$0x12ae4287"
K_QTY = "$0xe3fead7a"
K_PARENTS = "$0xd558e4da"
K_DATA = "$data"
K_DATA_ALT = "$0x7e480a7f"

# Money item/slot hashes & tier capacities
ITEM_CURRENCY_CASH = joaat("currency_cash")
ITEM_CHECKING = joaat("bank_checking")
ITEM_SAVINGS = joaat("bank_savings")
ITEM_WALLET = joaat("wallet")
SLOT_CASH_WALLET = joaat("slotid_currency_cash_20000")
CASH_MAX = 20_000

CHECKING_BOXES: Tuple[Tuple[int, int, int], ...] = (
    (0x26457C8E, 0x006854CF, 15_000),      # Standard
    (0x33894998, 0x81CC2559, 85_000),      # Silver ($100,000 total)
    (0x00FC0216, 0x9E5F7B71, 400_000),     # Gold ($500,000 total)
    (0xDB44180C, 0x33AFF5CF, 1_500_000),   # Black ($2,000,000 total)
)
SAVINGS_BOXES: Tuple[Tuple[int, int, int], ...] = (
    (0xCFEFDCF1, joaat("slotid_currency_cash_5000"), 5_000),
    (0xB84A2DA6, joaat("slotid_currency_cash_95000"), 95_000),
    (0xA61B8949, joaat("slotid_currency_cash_400000"), 400_000),
    (0x6AB81283, joaat("slotid_currency_cash_500000"), 500_000),
    (0x88E64EDF, joaat("slotid_currency_cash_1000000"), 1_000_000),
)

# Stats & Ledger keys
K_STAT_INT64_GROUP = "$0x97232209"
K_STAT_VALUES = "$0x450ce2f0"
K_STAT_BASES = "$0x4d20ff5b"
K_STAT_BASES_ALT = "$0x1b66c002"
K_STAT_OWNERS = "$0x46be9d78"
K_STAT_OWNERS_ALT = "$0x3446c72a"
K_STAT_NAMES = "$0x50983a95"

STAT_CHECKING = 262
STAT_CASH = 265
STAT_COMBINED = 274
STAT_SAVINGS = 275

LEDGER_CHECKING = "$0x1e1e8a08"
LEDGER_SAVINGS = "$0xf4a14422"
K_LEDGER_BALANCE = "$0x818f6f6d"

# World keys
CLOCK_KEYS = {
    "hour": "$0xc8893d05",
    "minute": "$0xfb8c5018",
    "second": "$0xae65d6cb",
    "day": "$0xdbcb068b",
    "month": "$0xbb64a995",
    "year": "$0x9ebbbabf",
}
SPAWN_SUB = "$0x45a134ec"
SPAWN_DATA = "$0xdee94c27"
SPAWN_LAST_TIME = "$0x98775f68"
K_HEALTH = "$0x0834e1d0"
K_MAX_HEALTH = "$0x4802abf7"
K_OUTFITS = "$0x32fe6867"
K_ARMOUR_PARTS = "$0x5e8a4ee1"
K_ARMOUR = "$0x45b925e3"
K_MAX_ARMOUR = "$0x9f8e2fa0"
HEALTH_MAX = 999_999_999.0

# Ammo definitions: (key, label, item_name, full_load)
SLOT_AMMO = joaat("slotid_ammo")
AMMO_CATALOG: Tuple[Tuple[str, str, str, int], ...] = (
    ("pistol", "Pistol Ammo", "ammo_pistol", 250),
    ("revolver", "Revolver Ammo", "ammo_revolver", 180),
    ("smg", "SMG Ammo", "ammo_smg", 300),
    ("assault_rifle", "Assault Rifle Ammo", "ammo_assault_rifle", 300),
    ("shotgun", "Shotgun Shells", "ammo_shotgun", 120),
    ("sniper", "Sniper Rifle Ammo", "ammo_sniper", 80),
    ("tactical_rifle", "Tactical Rifle Ammo", "ammo_tactical_rifle", 240),
    ("mg", "Machine Gun Ammo", "ammo_mg", 400),
    ("minigun", "Minigun Ammo", "ammo_minigun", 999),
    ("small_game", "Small Game Ammo", "ammo_small_game", 200),
    ("launched_rpg", "RPG Rockets", "ammo_launched_rpg", 5),
    ("launched_grenade", "Grenade Launcher Rounds", "ammo_launched_grenade", 12),
    ("speargun", "Speargun Harpoons", "ammo_launched_spear", 10),
    ("special_flare", "Flare Gun Flares", "ammo_special_flare", 5),
)
AMMO_BY_HASH: Dict[int, Tuple[str, str, int]] = {
    joaat(item_name): (key, label, full_load)
    for key, label, item_name, full_load in AMMO_CATALOG
}
AMMO_MAX_LIMIT = 2_147_483_647

NAMED_STATS: Dict[int, str] = {
    262: "Bank Checking Balance (BuckMe)",
    265: "Pocket Cash",
    266: "Safehouse Stash Cash",
    274: "Combined Cash + Checking",
    275: "Family Savings Balance",
}


class EditorError(RuntimeError):
    """Raised when an edit cannot be applied safely."""


def _unwrap_array(node: Any) -> Tuple[List[Any], List[str | int]]:
    """Support plain lists and GTA VI wrapped {"$content": ..., "$data": [...]} arrays."""
    if isinstance(node, list):
        return node, []
    if isinstance(node, dict):
        if K_DATA in node and isinstance(node[K_DATA], list):
            return node[K_DATA], [K_DATA]
        if K_DATA_ALT in node and isinstance(node[K_DATA_ALT], list):
            return node[K_DATA_ALT], [K_DATA_ALT]
    raise EditorError("Unexpected GTA VI array structure")


def _stat_group_arrays(group: Dict[str, Any]):
    bases_key = K_STAT_BASES if K_STAT_BASES in group else (K_STAT_BASES_ALT if K_STAT_BASES_ALT in group else None)
    owners_key = K_STAT_OWNERS if K_STAT_OWNERS in group else (K_STAT_OWNERS_ALT if K_STAT_OWNERS_ALT in group else None)
    if not bases_key or not owners_key or K_STAT_VALUES not in group:
        return None
    vals, val_suffix = _unwrap_array(group[K_STAT_VALUES])
    bases, _ = _unwrap_array(group[bases_key])
    owners, _ = _unwrap_array(group[owners_key])
    return vals, val_suffix, bases, owners


def _code_path(sec_hash: int, *rest: str | int) -> List[str | int]:
    return [CODE_ROOT, f"$0x{sec_hash:08x}", *rest]


def _parse_num(raw: bytes) -> int | float:
    return float(raw) if b"." in raw else int(raw)


# ---------------------------------------------------------------------------
# Money Editor
# ---------------------------------------------------------------------------

def _scan_inventory_money(inv: Dict[str, Any]) -> Dict[str, Any]:
    main = inv[K_MAIN]
    guids, _ = _unwrap_array(main[K_GUID])
    parents, _ = _unwrap_array(main[K_PARENT])
    items, _ = _unwrap_array(main[K_ITEM])
    slots, _ = _unwrap_array(main[K_SLOT])
    qtys, _ = _unwrap_array(main[K_QTY])
    parent_guids, _ = _unwrap_array(inv[K_PARENTS])

    guid_to_row = {g: idx for idx, g in enumerate(guids)}

    def parent_row(row_idx: int) -> Optional[int]:
        p_idx = parents[row_idx]
        if p_idx < 0 or p_idx >= len(parent_guids):
            return None
        return guid_to_row.get(parent_guids[p_idx])

    checking_rows: List[Tuple[int, int]] = []  # (row_idx, capacity)
    savings_rows: List[Tuple[int, int]] = []
    wallet_row: Optional[int] = None

    checking_cap_map = {box_item: cap for box_item, _, cap in CHECKING_BOXES}
    savings_cap_map = {box_item: cap for box_item, _, cap in SAVINGS_BOXES}

    for idx, item_id in enumerate(items):
        if item_id != ITEM_CURRENCY_CASH:
            continue
        box_idx = parent_row(idx)
        if box_idx is None:
            continue
        box_item = items[box_idx]
        acct_idx = parent_row(box_idx)
        acct_item = items[acct_idx] if acct_idx is not None else None

        if acct_item == ITEM_CHECKING and box_item in checking_cap_map:
            checking_rows.append((idx, max(checking_cap_map[box_item], qtys[idx])))
        elif acct_item == ITEM_SAVINGS and box_item in savings_cap_map:
            savings_rows.append((idx, max(savings_cap_map[box_item], qtys[idx])))
        elif slots[idx] == SLOT_CASH_WALLET or acct_item == ITEM_WALLET or box_item == ITEM_WALLET:
            wallet_row = idx

    checking_total = sum(qtys[r] for r, _ in checking_rows)
    checking_max = sum(cap for _, cap in checking_rows)
    savings_total = sum(qtys[r] for r, _ in savings_rows)
    savings_max = sum(cap for _, cap in savings_rows)
    cash_total = qtys[wallet_row] if wallet_row is not None else 0

    return {
        "checking": checking_total,
        "checkingMax": checking_max,
        "checkingRows": checking_rows,
        "savings": savings_total,
        "savingsMax": savings_max,
        "savingsRows": savings_rows,
        "cash": cash_total,
        "cashMax": CASH_MAX if wallet_row is not None else 0,
        "walletRow": wallet_row,
    }


def read_money(archive: JsavArchive) -> Dict[str, Any]:
    if not archive.has_section(SEC_INV):
        return {"available": False}
    inv_doc = archive.get_section_json(SEC_INV)
    invs = inv_doc[CODE_ROOT][f"$0x{SEC_INV:08x}"][K_INVS]
    names = ("lucia", "jason")
    chars: Dict[str, Any] = {}
    for idx, name in enumerate(names):
        if idx < len(invs):
            info = _scan_inventory_money(invs[idx])
            chars[name] = {
                "checking": info["checking"],
                "checkingMax": info["checkingMax"],
                "savings": info["savings"],
                "savingsMax": info["savingsMax"],
                "cash": info["cash"],
                "cashMax": info["cashMax"],
            }
    return {"available": True, "characters": chars}


def apply_money(archive: JsavArchive, edits: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Apply money edits: {'lucia': {'checking': int, 'savings': int, 'cash': int}, 'jason': {...}}."""
    if not archive.has_section(SEC_INV):
        raise EditorError("Save has no inventory section")

    inv_bytes = archive.get_section_bytes(SEC_INV)
    inv_doc = json.loads(inv_bytes)
    invs = inv_doc[CODE_ROOT][f"$0x{SEC_INV:08x}"][K_INVS]
    log: List[Dict[str, Any]] = []
    updated_balances: Dict[str, Dict[str, int]] = {}

    for nth, char_name in enumerate(("lucia", "jason")):
        if nth >= len(invs):
            continue
        info = _scan_inventory_money(invs[nth])
        char_edit = edits.get(char_name) or {}
        _, qty_suffix = _unwrap_array(invs[nth][K_MAIN][K_QTY])
        qty_base = _code_path(SEC_INV, K_INVS, nth, K_MAIN, K_QTY, *qty_suffix)

        new_checking = info["checking"]
        new_savings = info["savings"]
        new_cash = info["cash"]
        qty_updates: Dict[int, bytes] = {}

        if "checking" in char_edit and char_edit["checking"] is not None:
            target = int(char_edit["checking"])
            if target < 0 or target > info["checkingMax"]:
                raise EditorError(f"{char_name} checking {target} out of range (0..{info['checkingMax']})")
            rem = target
            for row_idx, cap in info["checkingRows"]:
                put = min(rem, cap)
                qty_updates[row_idx] = str(put).encode("ascii")
                rem -= put
            new_checking = target
            log.append({"area": "money", "character": char_name, "field": "checking", "from": info["checking"], "to": target})

        if "savings" in char_edit and char_edit["savings"] is not None:
            target = int(char_edit["savings"])
            if target < 0 or target > info["savingsMax"]:
                raise EditorError(f"{char_name} savings {target} out of range (0..{info['savingsMax']})")
            rem = target
            for row_idx, cap in info["savingsRows"]:
                put = min(rem, cap)
                qty_updates[row_idx] = str(put).encode("ascii")
                rem -= put
            new_savings = target
            log.append({"area": "money", "character": char_name, "field": "savings", "from": info["savings"], "to": target})

        if "cash" in char_edit and char_edit["cash"] is not None:
            if info["walletRow"] is not None:
                target = int(char_edit["cash"])
                if target < 0 or target > CASH_MAX:
                    raise EditorError(f"{char_name} cash {target} out of range (0..{CASH_MAX})")
                qty_updates[info["walletRow"]] = str(target).encode("ascii")
                new_cash = target
                log.append({"area": "money", "character": char_name, "field": "cash", "from": info["cash"], "to": target})

        if qty_updates:
            inv_bytes = json_set_array_items(inv_bytes, qty_base, qty_updates)

        updated_balances[char_name] = {
            "checking": new_checking,
            "savings": new_savings,
            "cash": new_cash,
        }

    if not log:
        return log

    archive.set_section_bytes(SEC_INV, inv_bytes)

    # Mirror updated balances into Stats section if present
    if archive.has_section(SEC_STATS):
        stat_bytes = archive.get_section_bytes(SEC_STATS)
        stat_doc = json.loads(stat_bytes)
        group = stat_doc.get(CODE_ROOT, {}).get(f"$0x{SEC_STATS:08x}", {}).get(K_STAT_INT64_GROUP)
        parsed_group = _stat_group_arrays(group) if isinstance(group, dict) else None
        if parsed_group is not None:
            vals, val_suffix, bases, owners = parsed_group
            val_path = _code_path(SEC_STATS, K_STAT_INT64_GROUP, K_STAT_VALUES, *val_suffix)
            owner_to_char = {1: "lucia", 2: "jason"}
            stat_updates: Dict[int, bytes] = {}
            for i in range(min(len(vals), len(bases), len(owners))):
                cname = owner_to_char.get(owners[i])
                if not cname or cname not in updated_balances:
                    continue
                b = updated_balances[cname]
                if bases[i] == STAT_CHECKING:
                    stat_updates[i] = str(b["checking"]).encode("ascii")
                elif bases[i] == STAT_CASH:
                    stat_updates[i] = str(b["cash"]).encode("ascii")
                elif bases[i] == STAT_COMBINED:
                    stat_updates[i] = str(b["checking"] + b["cash"]).encode("ascii")
                elif bases[i] == STAT_SAVINGS:
                    stat_updates[i] = str(b["savings"]).encode("ascii")
            if stat_updates:
                stat_bytes = json_set_array_items(stat_bytes, val_path, stat_updates)
                archive.set_section_bytes(SEC_STATS, stat_bytes)

    # Mirror latest balance into BuckMe ledgers if present
    if archive.has_section(SEC_LEDGER):
        ledger_bytes = archive.get_section_bytes(SEC_LEDGER)
        ledger_doc = json.loads(ledger_bytes)
        root = ledger_doc.get(CODE_ROOT, {}).get(f"$0x{SEC_LEDGER:08x}", {})
        for ledger_key, field in ((LEDGER_CHECKING, "checking"), (LEDGER_SAVINGS, "savings")):
            entries = root.get(ledger_key)
            if isinstance(entries, list) and entries:
                last_idx = len(entries) - 1
                if isinstance(entries[last_idx], dict) and K_LEDGER_BALANCE in entries[last_idx]:
                    bal = updated_balances.get("lucia", {}).get(field, 0)
                    ledger_bytes = json_set_raw(
                        ledger_bytes,
                        _code_path(SEC_LEDGER, ledger_key, last_idx, K_LEDGER_BALANCE),
                        str(bal).encode("ascii"),
                    )
        archive.set_section_bytes(SEC_LEDGER, ledger_bytes)

    return log


# ---------------------------------------------------------------------------
# Ammo Editor
# ---------------------------------------------------------------------------

def read_ammo(archive: JsavArchive) -> Dict[str, Any]:
    if not archive.has_section(SEC_INV):
        return {"available": False}
    inv_doc = archive.get_section_json(SEC_INV)
    invs = inv_doc[CODE_ROOT][f"$0x{SEC_INV:08x}"][K_INVS]
    chars: Dict[str, List[Dict[str, Any]]] = {}

    for nth, char_name in enumerate(("lucia", "jason")):
        if nth >= len(invs):
            continue
        main = invs[nth][K_MAIN]
        items, _ = _unwrap_array(main[K_ITEM])
        slots, _ = _unwrap_array(main[K_SLOT])
        qtys, _ = _unwrap_array(main[K_QTY])
        rows: List[Dict[str, Any]] = []
        for idx, item_id in enumerate(items):
            if slots[idx] == SLOT_AMMO and item_id in AMMO_BY_HASH:
                key, label, full_load = AMMO_BY_HASH[item_id]
                rows.append(
                    {
                        "key": key,
                        "label": label,
                        "row": idx,
                        "quantity": int(qtys[idx]),
                        "full": full_load,
                        "max": AMMO_MAX_LIMIT,
                    }
                )
        chars[char_name] = rows
    return {"available": True, "characters": chars}


def apply_ammo(archive: JsavArchive, edits: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Apply ammo edits: {'refillAll': bool, 'lucia': {'pistol': 250}, 'jason': {...}}."""
    if not archive.has_section(SEC_INV):
        raise EditorError("Save has no inventory section")

    inv_bytes = archive.get_section_bytes(SEC_INV)
    inv_doc = json.loads(inv_bytes)
    invs = inv_doc[CODE_ROOT][f"$0x{SEC_INV:08x}"][K_INVS]
    refill_all = bool(edits.get("refillAll"))
    log: List[Dict[str, Any]] = []

    for nth, char_name in enumerate(("lucia", "jason")):
        if nth >= len(invs):
            continue
        main = invs[nth][K_MAIN]
        items, _ = _unwrap_array(main[K_ITEM])
        slots, _ = _unwrap_array(main[K_SLOT])
        qtys, qty_suffix = _unwrap_array(main[K_QTY])
        qty_base = _code_path(SEC_INV, K_INVS, nth, K_MAIN, K_QTY, *qty_suffix)
        char_edits = edits.get(char_name) or {}
        qty_updates: Dict[int, bytes] = {}

        for idx, item_id in enumerate(items):
            if slots[idx] != SLOT_AMMO or item_id not in AMMO_BY_HASH:
                continue
            key, label, full_load = AMMO_BY_HASH[item_id]
            target: Optional[int] = None
            if key in char_edits and char_edits[key] is not None:
                target = int(char_edits[key])
            elif refill_all:
                target = full_load

            if target is None:
                continue
            if target < 0 or target > AMMO_MAX_LIMIT:
                raise EditorError(f"{char_name} {label} must be 0 or higher")
            old_val = int(qtys[idx])
            if target != old_val:
                qty_updates[idx] = str(target).encode("ascii")
                log.append({"area": "ammo", "character": char_name, "label": label, "from": old_val, "to": target})

        if qty_updates:
            inv_bytes = json_set_array_items(inv_bytes, qty_base, qty_updates)

    if log:
        archive.set_section_bytes(SEC_INV, inv_bytes)
    return log


# ---------------------------------------------------------------------------
# World Editor (Clock, Health, Armour)
# ---------------------------------------------------------------------------

def _iter_container(container: Any):
    """Iterate (key_or_index, value) for both JSON objects (dict) and arrays (list)."""
    if isinstance(container, dict):
        return container.items()
    if isinstance(container, list):
        return enumerate(container)
    return ()


def read_world(archive: JsavArchive) -> Dict[str, Any]:
    out: Dict[str, Any] = {"available": False}
    if archive.has_section(SEC_SIMPLE):
        simple_b = archive.get_section_bytes(SEC_SIMPLE)
        clock = {k: int(_parse_num(json_get_raw(simple_b, _code_path(SEC_SIMPLE, v)))) for k, v in CLOCK_KEYS.items()}
        clock["month"] += 1  # Game stores months 0-based
        out["clock"] = clock
        out["available"] = True

    if archive.has_section(SEC_PED):
        ped_b = archive.get_section_bytes(SEC_PED)
        out["health"] = float(_parse_num(json_get_raw(ped_b, _code_path(SEC_PED, K_HEALTH))))
        out["healthMax"] = HEALTH_MAX
        out["available"] = True

    if archive.has_section(SEC_LOOKS):
        looks_doc = archive.get_section_json(SEC_LOOKS)
        outfits = looks_doc[CODE_ROOT][f"$0x{SEC_LOOKS:08x}"].get(K_OUTFITS, {})
        armour_cur = 0.0
        armour_max = 0.0
        for _, char_obj in _iter_container(outfits):
            if not isinstance(char_obj, dict):
                continue
            parts = char_obj.get(K_ARMOUR_PARTS, {})
            for _, part in _iter_container(parts):
                if isinstance(part, dict) and K_ARMOUR in part and K_MAX_ARMOUR in part:
                    armour_cur += float(part[K_ARMOUR])
                    armour_max += float(part[K_MAX_ARMOUR])
        out["armour"] = armour_cur
        out["armourMax"] = armour_max
        out["available"] = True

    return out


def apply_world(archive: JsavArchive, edits: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Apply world edits: {'time': {'hour': h, 'minute': m, 'second': s}, 'health': f, 'armour': 'full'}."""
    log: List[Dict[str, Any]] = []

    if edits.get("time"):
        if not archive.has_section(SEC_SIMPLE):
            raise EditorError("Save has no SimpleVariables clock section")
        t = edits["time"]
        hour, minute, second = int(t.get("hour", -1)), int(t.get("minute", -1)), int(t.get("second", 0))
        if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
            raise EditorError("Time must be between 00:00:00 and 23:59:59")

        simple_b = archive.get_section_bytes(SEC_SIMPLE)
        now = {k: int(_parse_num(json_get_raw(simple_b, _code_path(SEC_SIMPLE, v)))) for k, v in CLOCK_KEYS.items()}

        for sec_hash in (SEC_SIMPLE, SEC_PERSIST):
            if not archive.has_section(sec_hash):
                continue
            sec_b = archive.get_section_bytes(sec_hash)
            for field, val in (("hour", hour), ("minute", minute), ("second", second)):
                sec_b = json_set_raw(sec_b, _code_path(sec_hash, CLOCK_KEYS[field]), str(val).encode("ascii"))
            archive.set_section_bytes(sec_hash, sec_b)

        if archive.has_section(SEC_SPAWN):
            epoch = calendar.timegm((now["year"], now["month"] + 1, now["day"], hour, minute, second))
            spawn_b = archive.get_section_bytes(SEC_SPAWN)
            spawn_path = [SCRIPT_ROOT, f"$0x{SEC_SPAWN:08x}", SPAWN_SUB, SPAWN_DATA, SPAWN_LAST_TIME]
            spawn_b = json_set_raw(spawn_b, spawn_path, str(epoch).encode("ascii"))
            archive.set_section_bytes(SEC_SPAWN, spawn_b)

        log.append(
            {
                "area": "world",
                "label": "Time of day",
                "from": f"{now['hour']:02d}:{now['minute']:02d}",
                "to": f"{hour:02d}:{minute:02d}",
            }
        )

    if edits.get("health") is not None:
        if not archive.has_section(SEC_PED):
            raise EditorError("Save has no PlayerPed health section")
        val = float(edits["health"])
        if not (1.0 <= val <= HEALTH_MAX):
            raise EditorError(f"Health must be between 1 and {HEALTH_MAX}")
        ped_b = archive.get_section_bytes(SEC_PED)
        old = float(_parse_num(json_get_raw(ped_b, _code_path(SEC_PED, K_HEALTH))))
        ped_b = json_set_raw(ped_b, _code_path(SEC_PED, K_HEALTH), format_float_token(val))
        archive.set_section_bytes(SEC_PED, ped_b)
        log.append({"area": "world", "label": "Health", "from": old, "to": val})

    if edits.get("armour") == "full":
        if not archive.has_section(SEC_LOOKS):
            raise EditorError("Save has no CharacterLooks armour section")
        looks_b = archive.get_section_bytes(SEC_LOOKS)
        looks_doc = json.loads(looks_b)
        outfits = looks_doc[CODE_ROOT][f"$0x{SEC_LOOKS:08x}"].get(K_OUTFITS, {})
        before = 0.0
        after = 0.0
        for char_key, char_obj in _iter_container(outfits):
            if not isinstance(char_obj, dict):
                continue
            parts = char_obj.get(K_ARMOUR_PARTS, {})
            for part_key, part in _iter_container(parts):
                if isinstance(part, dict) and K_ARMOUR in part and K_MAX_ARMOUR in part:
                    cur = float(part[K_ARMOUR])
                    mx = float(part[K_MAX_ARMOUR])
                    before += cur
                    after += max(cur, mx)
                    if mx > cur:
                        looks_b = json_set_raw(
                            looks_b,
                            _code_path(SEC_LOOKS, K_OUTFITS, char_key, K_ARMOUR_PARTS, part_key, K_ARMOUR),
                            format_float_token(mx),
                        )
        archive.set_section_bytes(SEC_LOOKS, looks_b)
        log.append({"area": "world", "label": "Armour", "from": before, "to": after})

    return log


# ---------------------------------------------------------------------------
# Stats & Raw Save Data Browser
# ---------------------------------------------------------------------------

def read_stats(archive: JsavArchive, query: str = "") -> Dict[str, Any]:
    if not archive.has_section(SEC_STATS):
        return {"available": False, "rows": []}
    doc = archive.get_section_json(SEC_STATS)
    group = doc.get(CODE_ROOT, {}).get(f"$0x{SEC_STATS:08x}", {}).get(K_STAT_INT64_GROUP, {})
    parsed_group = _stat_group_arrays(group) if isinstance(group, dict) else None
    if parsed_group is None:
        return {"available": False, "rows": []}

    vals, _, bases, owners = parsed_group
    q = query.strip().lower()
    owner_label = {0: "Shared", 1: "Lucia", 2: "Jason"}

    rows: List[Dict[str, Any]] = []
    for idx in range(min(len(vals), len(bases), len(owners))):
        base_id = int(bases[idx])
        name = NAMED_STATS.get(base_id, f"Stat #{base_id}")
        owner = owner_label.get(int(owners[idx]), f"Owner {owners[idx]}")
        if q and q not in name.lower() and q not in str(base_id) and q not in owner.lower():
            continue
        rows.append(
            {
                "index": idx,
                "baseId": base_id,
                "name": name,
                "owner": owner,
                "value": vals[idx],
            }
        )
    return {"available": True, "total": len(vals), "rows": rows[:250]}


def apply_stat_edits(archive: JsavArchive, updates: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Edit int64 stats by row index: [{'index': int, 'value': int}]."""
    if not archive.has_section(SEC_STATS):
        raise EditorError("Save has no stats section")
    stat_b = archive.get_section_bytes(SEC_STATS)
    doc = json.loads(stat_b)
    group = doc[CODE_ROOT][f"$0x{SEC_STATS:08x}"][K_STAT_INT64_GROUP]
    vals, val_suffix = _unwrap_array(group[K_STAT_VALUES])
    val_path = _code_path(SEC_STATS, K_STAT_INT64_GROUP, K_STAT_VALUES, *val_suffix)
    log: List[Dict[str, Any]] = []

    val_updates: Dict[int, bytes] = {}
    for item in updates:
        idx = int(item["index"])
        new_val = int(item["value"])
        if idx < 0 or idx >= len(vals):
            raise EditorError(f"Stat index {idx} out of range")
        if new_val < -2_147_483_648 or new_val > 2_147_483_647:
            raise EditorError("Stat value must fit in signed 32-bit range")
        old_val = vals[idx]
        if new_val != old_val:
            val_updates[idx] = str(new_val).encode("ascii")
            log.append({"area": "stats", "index": idx, "from": old_val, "to": new_val})

    if val_updates:
        stat_b = json_set_array_items(stat_b, val_path, val_updates)
        archive.set_section_bytes(SEC_STATS, stat_b)
    return log


def list_sections(archive: JsavArchive) -> List[Dict[str, Any]]:
    return [
        {
            "hash": f"0x{e.section_hash:08x}",
            "name": KNOWN_SECTIONS.get(e.section_hash, f"Section 0x{e.section_hash:08x}"),
            "size": len(archive.sections[i]),
            "offset": e.offset,
        }
        for i, e in enumerate(archive.entries)
    ]


def patch_raw_scalar(archive: JsavArchive, section_hex: str, path: List[str | int], new_value: Any) -> Dict[str, Any]:
    """Safely patch a scalar (int, float, bool) inside any JSAV section in-place."""
    try:
        sec_hash = int(section_hex, 16)
    except ValueError as exc:
        raise EditorError(f"Invalid section hash: {section_hex!r}") from exc

    if not isinstance(new_value, (int, float, bool)):
        raise EditorError("Raw browser only allows editing scalar numbers or booleans")

    sec_b = archive.get_section_bytes(sec_hash)
    old_raw = json_get_raw(sec_b, path)
    old_val = json.loads(old_raw)
    if not isinstance(old_val, (int, float, bool)):
        raise EditorError("Target path is not a scalar value")

    if isinstance(new_value, bool):
        token = b"true" if new_value else b"false"
    elif isinstance(new_value, int):
        token = str(new_value).encode("ascii")
    else:
        token = format_float_token(new_value)

    updated = json_set_raw(sec_b, path, token)
    archive.set_section_bytes(sec_hash, updated)
    return {"section": f"0x{sec_hash:08x}", "path": path, "from": old_val, "to": new_value}


# ---------------------------------------------------------------------------
# Character Skills & Capacity Bars Editor
# ---------------------------------------------------------------------------

def read_skills(archive: JsavArchive) -> Dict[str, Any]:
    if not archive.has_section(SEC_SKILLS):
        return {"available": False, "characters": {}}
    doc = archive.get_section_json(SEC_SKILLS)
    root = doc.get(CODE_ROOT, {}).get(f"$0x{SEC_SKILLS:08x}", {})
    return {"available": True, "characters": root.get("characters", {})}


def apply_skills(archive: JsavArchive, edits: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Edit character skill levels (strength, cardio, focus) and capacity bars (0-100)."""
    if not archive.has_section(SEC_SKILLS):
        raise EditorError("Save has no character skills section")

    sec_b = archive.get_section_bytes(SEC_SKILLS)
    doc = json.loads(sec_b)
    chars = doc.get(CODE_ROOT, {}).get(f"$0x{SEC_SKILLS:08x}", {}).get("characters", {})
    max_all = bool(edits.get("maxAll"))
    log: List[Dict[str, Any]] = []

    level_caps = {
        "lucia": {"strength": 5, "cardio": 4, "focus": 4},
        "jason": {"strength": 4, "cardio": 4, "focus": 4},
    }
    bars = ("healthBar", "staminaBar", "meleeBar", "focusBar", "specialMeter")

    for who in ("lucia", "jason"):
        if who not in chars:
            continue
        cur = chars[who]
        char_edit = edits.get(who) or {}

        for lvl_key, cap in level_caps[who].items():
            if lvl_key not in cur:
                continue
            target = cap if max_all else char_edit.get(lvl_key)
            if target is None:
                continue
            target = int(target)
            if not (1 <= target <= cap):
                raise EditorError(f"{who} {lvl_key} must be 1..{cap}")
            if target != cur[lvl_key]:
                sec_b = json_set_raw(sec_b, _code_path(SEC_SKILLS, "characters", who, lvl_key), str(target).encode("ascii"))
                log.append({"area": "skills", "character": who, "field": lvl_key, "from": cur[lvl_key], "to": target})

        for bar_key in bars:
            if bar_key not in cur:
                continue
            target = 100 if max_all else char_edit.get(bar_key)
            if target is None:
                continue
            target = int(target)
            if not (0 <= target <= 100):
                raise EditorError(f"{who} {bar_key} must be 0..100")
            if target != cur[bar_key]:
                sec_b = json_set_raw(sec_b, _code_path(SEC_SKILLS, "characters", who, bar_key), str(target).encode("ascii"))
                log.append({"area": "skills", "character": who, "field": bar_key, "from": cur[bar_key], "to": target})

    if log:
        archive.set_section_bytes(SEC_SKILLS, sec_b)
    return log


# ---------------------------------------------------------------------------
# Garage & License Plates Editor
# ---------------------------------------------------------------------------

def read_garage(archive: JsavArchive) -> Dict[str, Any]:
    if not archive.has_section(SEC_GARAGE):
        return {"available": False, "vehicles": [], "plateStyles": list(PLATE_STYLES)}
    doc = archive.get_section_json(SEC_GARAGE)
    root = doc.get(CODE_ROOT, {}).get(f"$0x{SEC_GARAGE:08x}", {})
    return {
        "available": True,
        "vehicles": root.get("vehicles", []),
        "plateStyles": list(PLATE_STYLES),
    }


def apply_garage(archive: JsavArchive, edits: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Edit parked vehicles' plate text (1-8 chars), plate style, and tracker status."""
    if not archive.has_section(SEC_GARAGE):
        raise EditorError("Save has no garage section")

    sec_b = archive.get_section_bytes(SEC_GARAGE)
    doc = json.loads(sec_b)
    vehicles = doc.get(CODE_ROOT, {}).get(f"$0x{SEC_GARAGE:08x}", {}).get("vehicles", [])
    remove_all_trackers = bool(edits.get("removeAllTrackers"))
    bulletproof_all = bool(edits.get("bulletproofAll"))
    updates = edits.get("vehicles") or []
    by_idx = {int(u["index"]): u for u in updates if "index" in u}
    log: List[Dict[str, Any]] = []
    needs_doc_rewrite = False

    add_veh = edits.get("addVehicle")
    if isinstance(add_veh, dict):
        name = str(add_veh.get("name") or "").strip()[:80]
        if not name:
            raise EditorError("Select a vehicle to add to garage")
        plate = str(add_veh.get("plate") or "DAMO VI").strip().upper()[:8]
        if not plate or not all(c.isalnum() or c == " " for c in plate):
            plate = "DAMO VI"
        style = str(add_veh.get("plateStyle") or PLATE_STYLES[0])
        if style not in PLATE_STYLES:
            style = PLATE_STYLES[0]
        garage_loc = str(add_veh.get("garage") or "Vice Beach Safehouse").strip()[:64] or "Vice Beach Safehouse"
        entry: Dict[str, Any] = {
            "name": name,
            "garage": garage_loc,
            "plate": plate,
            "plateStyle": style,
            "hasTracker": bool(add_veh.get("hasTracker", False)),
            "bulletproofTires": bool(add_veh.get("bulletproofTires", True)),
            "bulletproofWindows": bool(add_veh.get("bulletproofWindows", True)),
        }
        model_key = str(add_veh.get("model") or "").strip()[:64]
        if model_key:
            entry["model"] = model_key
        model_id = str(add_veh.get("id") or "").strip()[:16]
        if model_id:
            entry["id"] = model_id
        vehicles.append(entry)
        needs_doc_rewrite = True
        log.append({"area": "garage", "action": "add", "vehicle": name, "garage": garage_loc, "plate": plate})

    rep_veh = edits.get("replaceVehicle")
    if isinstance(rep_veh, dict) and "index" in rep_veh:
        ridx = int(rep_veh["index"])
        if not (0 <= ridx < len(vehicles)):
            raise EditorError("Selected garage slot does not exist")
        name = str(rep_veh.get("name") or "").strip()[:80]
        if not name:
            raise EditorError("Select a vehicle to replace with")
        old_name = vehicles[ridx].get("name", f"#{ridx}")
        vehicles[ridx]["name"] = name
        if rep_veh.get("model"):
            vehicles[ridx]["model"] = str(rep_veh["model"]).strip()[:64]
        if rep_veh.get("id"):
            vehicles[ridx]["id"] = str(rep_veh["id"]).strip()[:16]
        if rep_veh.get("plate"):
            pl = str(rep_veh["plate"]).strip().upper()[:8]
            if pl and all(c.isalnum() or c == " " for c in pl):
                vehicles[ridx]["plate"] = pl
        needs_doc_rewrite = True
        log.append({"area": "garage", "action": "replace", "index": ridx, "from": old_name, "to": name})

    for idx, veh in enumerate(vehicles):
        upd = by_idx.get(idx, {})
        if "plate" in upd and upd["plate"] is not None:
            plate = str(upd["plate"]).strip().upper()
            if not (1 <= len(plate) <= 8) or not all(c.isalnum() or c == " " for c in plate):
                raise EditorError("License plate must be 1-8 letters, numbers, or spaces")
            if plate != veh.get("plate"):
                if "plate" in veh and not needs_doc_rewrite:
                    sec_b = json_set_raw(
                        sec_b,
                        _code_path(SEC_GARAGE, "vehicles", idx, "plate"),
                        json.dumps(plate).encode("utf-8"),
                    )
                else:
                    needs_doc_rewrite = True
                log.append({"area": "garage", "vehicle": veh.get("name", f"#{idx}"), "field": "plate", "from": veh.get("plate"), "to": plate})
                veh["plate"] = plate

        if "plateStyle" in upd and upd["plateStyle"] is not None:
            style = str(upd["plateStyle"])
            if style not in PLATE_STYLES:
                raise EditorError(f"Unknown plate style: {style!r}")
            if style != veh.get("plateStyle"):
                if "plateStyle" in veh and not needs_doc_rewrite:
                    sec_b = json_set_raw(
                        sec_b,
                        _code_path(SEC_GARAGE, "vehicles", idx, "plateStyle"),
                        json.dumps(style).encode("utf-8"),
                    )
                else:
                    needs_doc_rewrite = True
                log.append({"area": "garage", "vehicle": veh.get("name", f"#{idx}"), "field": "plateStyle", "from": veh.get("plateStyle"), "to": style})
                veh["plateStyle"] = style

        want_tracker = False if remove_all_trackers else upd.get("hasTracker")
        if want_tracker is not None:
            want_tracker = bool(want_tracker)
            if want_tracker != bool(veh.get("hasTracker")):
                if "hasTracker" in veh and not needs_doc_rewrite:
                    sec_b = json_set_raw(
                        sec_b,
                        _code_path(SEC_GARAGE, "vehicles", idx, "hasTracker"),
                        b"true" if want_tracker else b"false",
                    )
                else:
                    needs_doc_rewrite = True
                log.append({"area": "garage", "vehicle": veh.get("name", f"#{idx}"), "field": "hasTracker", "from": bool(veh.get("hasTracker")), "to": want_tracker})
                veh["hasTracker"] = want_tracker

        for bp_key in ("bulletproofTires", "bulletproofWindows"):
            want_bp = True if bulletproof_all else upd.get(bp_key)
            if want_bp is not None:
                want_bp = bool(want_bp)
                if want_bp != bool(veh.get(bp_key, False)):
                    if bp_key in veh and not needs_doc_rewrite:
                        sec_b = json_set_raw(
                            sec_b,
                            _code_path(SEC_GARAGE, "vehicles", idx, bp_key),
                            b"true" if want_bp else b"false",
                        )
                    else:
                        needs_doc_rewrite = True
                    log.append({"area": "garage", "vehicle": veh.get("name", f"#{idx}"), "field": bp_key, "from": bool(veh.get(bp_key, False)), "to": want_bp})
                    veh[bp_key] = want_bp

    if log:
        if needs_doc_rewrite:
            sec_b = json.dumps(doc).encode("utf-8")
        archive.set_section_bytes(SEC_GARAGE, sec_b)
    return log


# ---------------------------------------------------------------------------
# Story Cheats Unlocker
# ---------------------------------------------------------------------------

def read_cheats(archive: JsavArchive) -> Dict[str, Any]:
    if not archive.has_section(SEC_CHEATS):
        return {"available": False, "unlocked": [], "catalog": [], "preStoryEnabled": False}
    doc = archive.get_section_json(SEC_CHEATS)
    root = doc.get(CODE_ROOT, {}).get(f"$0x{SEC_CHEATS:08x}", {})
    unlocked = set(root.get("unlocked", []))
    catalog = [
        {"id": cid, "name": name, "category": cat, "unlocked": cid in unlocked}
        for cid, name, cat in STORY_CHEATS
    ]
    return {
        "available": True,
        "unlockedCount": len(unlocked),
        "total": len(STORY_CHEATS),
        "preStoryEnabled": bool(root.get("preStoryEnabled", False)),
        "catalog": catalog,
    }


def apply_cheats(archive: JsavArchive, edits: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Unlock all or selected story cheats and optional pre-story usage flag."""
    if not archive.has_section(SEC_CHEATS):
        raise EditorError("Save has no story cheats section")

    sec_b = archive.get_section_bytes(SEC_CHEATS)
    doc = json.loads(sec_b)
    root = doc.get(CODE_ROOT, {}).get(f"$0x{SEC_CHEATS:08x}", {})
    current = set(root.get("unlocked", []))
    valid_ids = [cid for cid, _, _ in STORY_CHEATS]
    log: List[Dict[str, Any]] = []

    new_unlocked = set(current)
    if edits.get("unlockAll"):
        new_unlocked.update(valid_ids)
    if isinstance(edits.get("enable"), list):
        for cid in edits["enable"]:
            if cid not in valid_ids:
                raise EditorError(f"Unknown cheat ID: {cid!r}")
            new_unlocked.add(cid)
    if isinstance(edits.get("disable"), list):
        for cid in edits["disable"]:
            new_unlocked.discard(cid)

    ordered = [cid for cid in valid_ids if cid in new_unlocked]
    if ordered != root.get("unlocked", []):
        sec_b = json_set_raw(
            sec_b,
            _code_path(SEC_CHEATS, "unlocked"),
            json.dumps(ordered).encode("utf-8"),
        )
        log.append({"area": "cheats", "label": "Story cheats unlocked", "from": len(current), "to": len(ordered)})

    if "preStoryEnabled" in edits and edits["preStoryEnabled"] is not None:
        want_pre = bool(edits["preStoryEnabled"])
        if want_pre != bool(root.get("preStoryEnabled", False)):
            sec_b = json_set_raw(
                sec_b,
                _code_path(SEC_CHEATS, "preStoryEnabled"),
                b"true" if want_pre else b"false",
            )
            log.append({"area": "cheats", "label": "Use cheats before story ends", "from": bool(root.get("preStoryEnabled", False)), "to": want_pre})

    if log:
        archive.set_section_bytes(SEC_CHEATS, sec_b)
    return log


# ---------------------------------------------------------------------------
# Premium Lab (Experimental Character & Object Mod Overrides)
# ---------------------------------------------------------------------------

def _default_premium_state() -> Dict[str, Any]:
    return {
        "characterSwaps": {"lucia": None, "jason": None},
        "objectSwaps": [],
        "superAmmoAmount": 999999,
        "vipOverdriveApplied": False,
        "allGunAttachments": False,
        "allClothesUnlocked": False,
        "allItemsUnlocked": False,
        "unlimitedZombix": False,
        "zombixAmount": 0,
        "unlimitedAdrenaline": False,
        "adrenalineAmount": 0,
    }


def read_player_coords(archive: JsavArchive) -> Optional[Dict[str, float]]:
    """Read live player (X, Y, Z) coordinates from SEC_PED or SEC_SPAWN."""
    if archive.has_section(SEC_PED):
        try:
            doc = archive.get_section_json(SEC_PED)
            pos = doc.get(CODE_ROOT, {}).get(f"$0x{SEC_PED:08x}", {}).get(K_PED_POS)
            if isinstance(pos, dict) and "$x" in pos and "$y" in pos and "$z" in pos:
                return {"x": float(pos["$x"]), "y": float(pos["$y"]), "z": float(pos["$z"])}
        except Exception:
            pass
    if archive.has_section(SEC_SPAWN):
        try:
            doc = archive.get_section_json(SEC_SPAWN)
            pos = (
                doc.get(SCRIPT_ROOT, {})
                .get(f"$0x{SEC_SPAWN:08x}", {})
                .get(SPAWN_SUB, {})
                .get(SPAWN_DATA, {})
                .get(SPAWN_POS)
            )
            if isinstance(pos, dict) and "$x" in pos and "$y" in pos and "$z" in pos:
                return {"x": float(pos["$x"]), "y": float(pos["$y"]), "z": float(pos["$z"])}
        except Exception:
            pass
    return None


def read_premium(archive: JsavArchive) -> Dict[str, Any]:
    state = _default_premium_state()
    if archive.has_section(SEC_PREMIUM):
        doc = archive.get_section_json(SEC_PREMIUM)
        saved = doc.get(CODE_ROOT, {}).get(f"$0x{SEC_PREMIUM:08x}", {})
        if isinstance(saved, dict):
            state.update(saved)
    coords = read_player_coords(archive)
    if coords is None and isinstance(state.get("lastTeleport"), dict):
        lt = state["lastTeleport"]
        if all(k in lt for k in ("x", "y", "z")):
            coords = {"x": float(lt["x"]), "y": float(lt["y"]), "z": float(lt["z"])}
    return {
        "available": True,
        "state": state,
        "currentCoords": coords,
        "characterCatalog": [
            {"id": cid, "name": name, "category": cat, "hash": h} for cid, name, cat, h in PREMIUM_CHARACTER_MODELS
        ],
        "objectCatalog": [
            {"id": oid, "name": name, "hash": h} for oid, name, h in PREMIUM_OBJECT_SWAPS
        ],
        "teleportCatalog": [
            {"id": tid, "name": name, "region": region, "x": x, "y": y, "z": z}
            for tid, name, region, x, y, z in PREMIUM_TELEPORT_PRESETS
        ],
        "attachmentCatalog": list(PREMIUM_GUN_ATTACHMENTS),
        "clothingCatalog": list(PREMIUM_CLOTHING_CATEGORIES),
        "itemCatalog": list(PREMIUM_GAME_ITEM_CATEGORIES),
    }


def _write_premium_state(archive: JsavArchive, state: Dict[str, Any]) -> None:
    payload = json.dumps({CODE_ROOT: {f"$0x{SEC_PREMIUM:08x}": state}}).encode("utf-8")
    if archive.has_section(SEC_PREMIUM):
        archive.set_section_bytes(SEC_PREMIUM, payload)
    else:
        # Insert at code_count boundary so code sections stay [0..code_count) and script sections stay intact
        from .jsav import SectionEntry
        import struct

        hdr = bytearray(archive.header_prefix)
        code_count = struct.unpack_from("<I", hdr, 8)[0]
        insert_idx = min(code_count, len(archive.entries))
        archive.entries.insert(insert_idx, SectionEntry(SEC_PREMIUM, 0, 0, 0, len(payload)))
        archive.sections.insert(insert_idx, payload)
        if len(archive.sections) > 1:
            gap_idx = min(insert_idx, len(archive.gaps))
            archive.gaps.insert(gap_idx, b"")
        struct.pack_into("<I", hdr, 8, code_count + 1)
        dir_insert = 16 + insert_idx * 20
        hdr[dir_insert:dir_insert] = b"\x00" * 20
        archive.header_prefix = bytes(hdr)
        archive._dirty.add(insert_idx)


def apply_premium(archive: JsavArchive, edits: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Apply Premium Lab experimental mods: characterSwap, objectSwap, stampAllPlates, vipOverdrive."""
    cur = read_premium(archive)["state"]
    log: List[Dict[str, Any]] = []

    if "characterSwap" in edits and edits["characterSwap"]:
        sw = edits["characterSwap"]
        who = str(sw.get("character", "lucia")).lower()
        if who not in ("lucia", "jason"):
            raise EditorError("Character must be lucia or jason")
        if sw.get("restore"):
            cur["characterSwaps"][who] = None
            log.append({"area": "premium", "label": f"Restored {who}'s original model"})
        else:
            model_hash = str(sw.get("hash", "")).strip()
            model_name = str(sw.get("name", model_hash)).strip()[:64]
            if not model_hash:
                raise EditorError("Model preset or custom hash is required")
            cur["characterSwaps"][who] = {"name": model_name, "hash": model_hash}
            log.append({"area": "premium", "label": f"Swapped {who} -> {model_name} ({model_hash})"})

    if "objectSwap" in edits and edits["objectSwap"]:
        osw = edits["objectSwap"]
        slot_idx = int(osw.get("slotIndex", 0))
        obj_hash = str(osw.get("hash", "")).strip()
        obj_name = str(osw.get("name", obj_hash)).strip()[:64]
        if not obj_hash:
            raise EditorError("Object preset or custom hash is required")
        # Update demo garage vehicle name if SEC_GARAGE exists
        if archive.has_section(SEC_GARAGE):
            g_doc = archive.get_section_json(SEC_GARAGE)
            vehs = g_doc.get(CODE_ROOT, {}).get(f"$0x{SEC_GARAGE:08x}", {}).get("vehicles", [])
            if 0 <= slot_idx < len(vehs):
                g_bytes = archive.get_section_bytes(SEC_GARAGE)
                g_bytes = json_set_raw(
                    g_bytes,
                    _code_path(SEC_GARAGE, "vehicles", slot_idx, "name"),
                    json.dumps(f"[OBJ] {obj_name}").encode("utf-8"),
                )
                archive.set_section_bytes(SEC_GARAGE, g_bytes)
        swaps = [x for x in cur.get("objectSwaps", []) if x.get("slotIndex") != slot_idx]
        swaps.append({"slotIndex": slot_idx, "name": obj_name, "hash": obj_hash})
        cur["objectSwaps"] = swaps
        log.append({"area": "premium", "label": f"Replaced garage slot #{slot_idx + 1} with {obj_name} ({obj_hash})"})

    if "clearObjectSwaps" in edits and edits["clearObjectSwaps"]:
        cur["objectSwaps"] = []
        log.append({"area": "premium", "label": "Cleared all object-swapped vehicle overrides"})

    if "stampAllPlates" in edits and edits["stampAllPlates"]:
        sp = edits["stampAllPlates"]
        plate = str(sp.get("plate", "DAMO")).strip().upper()
        style = str(sp.get("style", "Gold VIP"))
        if archive.has_section(SEC_GARAGE):
            vehs = read_garage(archive).get("vehicles", [])
            if vehs:
                log.extend(
                    apply_garage(
                        archive,
                        {
                            "removeAllTrackers": True,
                            "vehicles": [{"index": i, "plate": plate, "plateStyle": style} for i in range(len(vehs))],
                        },
                    )
                )
        cur["lastStampedPlate"] = {"plate": plate, "style": style}
        log.append({"area": "premium", "label": f"Stamped all garage plates with '{plate}' ({style})"})

    if edits.get("vipOverdrive"):
        ammo_amt = int(edits.get("superAmmoAmount", 999999))
        if archive.has_section(SEC_INV):
            m = read_money(archive).get("characters", {})
            m_edits = {}
            for who, c in m.items():
                entry = {}
                if c["checkingMax"] > 0:
                    entry["checking"] = c["checkingMax"]
                if c["savingsMax"] > 0:
                    entry["savings"] = c["savingsMax"]
                if c["cashMax"] > 0:
                    entry["cash"] = c["cashMax"]
                if entry:
                    m_edits[who] = entry
            if m_edits:
                log.extend(apply_money(archive, m_edits))

            a = read_ammo(archive).get("characters", {})
            a_edits: Dict[str, Any] = {}
            for who, rows in a.items():
                if rows:
                    a_edits[who] = {r["key"]: ammo_amt for r in rows}
            if a_edits:
                log.extend(apply_ammo(archive, a_edits))

        w_edit: Dict[str, Any] = {}
        if archive.has_section(SEC_PED):
            w_edit["health"] = 999_999_999
        if archive.has_section(SEC_LOOKS):
            w_edit["armour"] = "full"
        if w_edit:
            log.extend(apply_world(archive, w_edit))
        if archive.has_section(SEC_SKILLS):
            log.extend(apply_skills(archive, {"maxAll": True}))
        if archive.has_section(SEC_CHEATS):
            log.extend(apply_cheats(archive, {"unlockAll": True, "preStoryEnabled": True}))
        cur["vipOverdriveApplied"] = True
        cur["superAmmoAmount"] = ammo_amt
        cur["allGunAttachments"] = True
        cur["allClothesUnlocked"] = True
        cur["allItemsUnlocked"] = True
        cur["unlimitedZombix"] = True
        cur["zombixAmount"] = UNLIMITED_ITEM_QTY
        cur["unlimitedAdrenaline"] = True
        cur["adrenalineAmount"] = UNLIMITED_ITEM_QTY
        log.append({"area": "premium", "label": f"VIP Overdrive applied (999,999,999 HP + {ammo_amt:,} ammo + All Unlocks + Unlimited Zombix & Adrenaline)"})

    if edits.get("unlockEverythingMega"):
        edits = {
            **edits,
            "unlockAllAttachments": True,
            "unlockAllClothes": True,
            "unlockAllItems": True,
            "unlimitedZombix": True,
            "unlimitedAdrenaline": True,
        }

    if edits.get("unlockAllAttachments"):
        cur["allGunAttachments"] = True
        log.append({"area": "premium", "label": f"Unlocked all {len(PREMIUM_GUN_ATTACHMENTS)} gun attachment groups"})

    if edits.get("unlockAllClothes"):
        cur["allClothesUnlocked"] = True
        log.append({"area": "premium", "label": f"Unlocked all {len(PREMIUM_CLOTHING_CATEGORIES)} clothing & outfit categories"})

    if edits.get("unlockAllItems"):
        cur["allItemsUnlocked"] = True
        if archive.has_section(SEC_INV):
            try:
                log.extend(apply_ammo(archive, {"refillAll": True}))
            except Exception:
                pass
        log.append({"area": "premium", "label": f"Unlocked every game item category ({len(PREMIUM_GAME_ITEM_CATEGORIES)} categories)"})

    def _boost_inventory_hashes(target_hashes: set[int], qty: int) -> int:
        if not archive.has_section(SEC_INV):
            return 0
        inv_b = archive.get_section_bytes(SEC_INV)
        doc = json.loads(inv_b)
        invs_obj = doc.get(CODE_ROOT, {}).get(f"$0x{SEC_INV:08x}", {}).get(K_INVS)
        if invs_obj is None:
            return 0
        try:
            invs, invs_wrap = _unwrap_array(invs_obj)
        except EditorError:
            return 0
        patched = 0
        for inv_idx, inv in enumerate(invs):
            if not isinstance(inv, dict) or K_MAIN not in inv:
                continue
            try:
                rows, main_wrap = _unwrap_array(inv[K_MAIN])
            except EditorError:
                continue
            updates: Dict[int, bytes] = {}
            for r_idx, row in enumerate(rows):
                if isinstance(row, dict) and isinstance(row.get(K_ITEM), int) and row[K_ITEM] in target_hashes:
                    updates[r_idx] = str(qty).encode("ascii")
            if updates:
                base_path: List[Any] = [CODE_ROOT, f"$0x{SEC_INV:08x}", K_INVS]
                if invs_wrap:
                    base_path.append(invs_wrap)
                base_path.extend([inv_idx, K_MAIN])
                if main_wrap:
                    base_path.append(main_wrap)
                inv_b = json_set_array_items(inv_b, base_path, K_QTY, updates)
                patched += len(updates)
        if patched:
            archive.set_section_bytes(SEC_INV, inv_b)
        return patched

    if edits.get("unlimitedZombix"):
        qty = int(edits.get("zombixAmount") or UNLIMITED_ITEM_QTY)
        cur["unlimitedZombix"] = True
        cur["zombixAmount"] = qty
        n_rows = _boost_inventory_hashes(ITEM_ZOMBIX_HASHES, qty)
        log.append({"area": "premium", "label": f"Unlimited Zombix enabled ({qty:,})", "inventoryRowsUpdated": n_rows})

    if edits.get("unlimitedAdrenaline"):
        qty = int(edits.get("adrenalineAmount") or UNLIMITED_ITEM_QTY)
        cur["unlimitedAdrenaline"] = True
        cur["adrenalineAmount"] = qty
        n_rows = _boost_inventory_hashes(ITEM_ADRENALINE_HASHES, qty)
        log.append({"area": "premium", "label": f"Unlimited Adrenaline enabled ({qty:,})", "inventoryRowsUpdated": n_rows})

    if isinstance(edits.get("worldExtras"), dict):
        wx = edits["worldExtras"]
        cur["worldExtras"] = {
            "weather": str(wx.get("weather", "Clear & Sunny")),
            "wantedLevel": max(0, min(5, int(wx.get("wantedLevel", 0)))),
            "neverWanted": bool(wx.get("neverWanted", False)),
            "freezeTime": bool(wx.get("freezeTime", False)),
        }
        log.append({"area": "premium", "label": f"World extras updated ({cur['worldExtras']['weather']}, Wanted {cur['worldExtras']['wantedLevel']}★)"})

    if isinstance(edits.get("characterTuning"), dict):
        ct = cur.get("characterTuning") or {}
        for who in ("lucia", "jason"):
            if isinstance(edits["characterTuning"].get(who), dict):
                ct[who] = edits["characterTuning"][who]
                log.append({"area": "premium", "label": f"Updated {who.title()} tuning sliders"})
        cur["characterTuning"] = ct

    if "teleport" in edits and edits["teleport"]:
        tp = edits["teleport"]
        try:
            x = float(tp["x"])
            y = float(tp["y"])
            z = float(tp["z"])
        except (KeyError, TypeError, ValueError) as exc:
            raise EditorError("Teleport requires valid numeric X, Y, and Z coordinates") from exc
        if not (-15000.0 <= x <= 15000.0 and -15000.0 <= y <= 15000.0 and -500.0 <= z <= 5000.0):
            raise EditorError("Coordinates out of safe map bounds (X/Y: -15000..15000, Z: -500..5000)")
        tp_name = str(tp.get("name") or f"Custom ({x:.1f}, {y:.1f}, {z:.1f})").strip()[:80]
        old_coords = read_player_coords(archive)
        updated_sections = 0

        if archive.has_section(SEC_PED):
            ped_doc = archive.get_section_json(SEC_PED)
            ped_pos = ped_doc.get(CODE_ROOT, {}).get(f"$0x{SEC_PED:08x}", {}).get(K_PED_POS)
            if isinstance(ped_pos, dict) and "$x" in ped_pos and "$y" in ped_pos and "$z" in ped_pos:
                ped_b = archive.get_section_bytes(SEC_PED)
                ped_b = json_set_raw(ped_b, _code_path(SEC_PED, K_PED_POS, "$x"), format_float_token(x))
                ped_b = json_set_raw(ped_b, _code_path(SEC_PED, K_PED_POS, "$y"), format_float_token(y))
                ped_b = json_set_raw(ped_b, _code_path(SEC_PED, K_PED_POS, "$z"), format_float_token(z))
                archive.set_section_bytes(SEC_PED, ped_b)
                updated_sections += 1

        if archive.has_section(SEC_SPAWN):
            sp_doc = archive.get_section_json(SEC_SPAWN)
            sp_pos = (
                sp_doc.get(SCRIPT_ROOT, {})
                .get(f"$0x{SEC_SPAWN:08x}", {})
                .get(SPAWN_SUB, {})
                .get(SPAWN_DATA, {})
                .get(SPAWN_POS)
            )
            if isinstance(sp_pos, dict) and "$x" in sp_pos and "$y" in sp_pos and "$z" in sp_pos:
                sp_b = archive.get_section_bytes(SEC_SPAWN)
                base = [SCRIPT_ROOT, f"$0x{SEC_SPAWN:08x}", SPAWN_SUB, SPAWN_DATA, SPAWN_POS]
                sp_b = json_set_raw(sp_b, base + ["$x"], format_float_token(x))
                sp_b = json_set_raw(sp_b, base + ["$y"], format_float_token(y))
                sp_b = json_set_raw(sp_b, base + ["$z"], format_float_token(z))
                archive.set_section_bytes(SEC_SPAWN, sp_b)
                updated_sections += 1

        cur["lastTeleport"] = {"name": tp_name, "x": round(x, 3), "y": round(y, 3), "z": round(z, 3)}
        log.append(
            {
                "area": "premium",
                "label": f"Teleported to {tp_name} ({x:.2f}, {y:.2f}, {z:.2f})",
                "from": old_coords,
                "to": {"x": round(x, 3), "y": round(y, 3), "z": round(z, 3)},
                "sectionsUpdated": updated_sections,
            }
        )

    if log:
        _write_premium_state(archive, cur)
    return log


def summarize_save(archive: JsavArchive) -> Dict[str, Any]:
    """Return a complete UI summary of a JSAV archive."""
    return {
        "money": read_money(archive),
        "ammo": read_ammo(archive),
        "world": read_world(archive),
        "skills": read_skills(archive),
        "garage": read_garage(archive),
        "cheats": read_cheats(archive),
        "premium": read_premium(archive),
        "stats": read_stats(archive),
        "sections": list_sections(archive),
    }
