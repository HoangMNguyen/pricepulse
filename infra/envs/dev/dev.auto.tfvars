# Non-secret environment values. Edit before the first apply.
alert_recipients       = ["hoangmnguyen.work@gmail.com"]
ses_sender             = "hoangmnguyen.work@gmail.com"
github_repo            = "HoangMNguyen/pricepulse"
alert_min_discount_pct = 20

# IKEA stock: delivery status for this ZIP code, and stock at every US store that answered on
# 2026-12-20 (62 of the 63 known codes; Gaithersburg MD, 716, returned none). By state.
ikea_zip = "19145"
ikea_stores = [
  # AL: Huntsville
  "1232",
  # AZ: Phoenix, Tempe
  "1132", "209",
  # CA: Arcadia, Burbank, Carson, Costa Mesa, Covina, Culver City, East Palo Alto, Emeryville,
  # San Diego, San Francisco, West Sacramento
  "680", "399", "162", "167", "413", "1284", "347", "165", "166", "658", "157",
  # CO: Centennial
  "064",
  # CT: New Haven
  "213",
  # FL: Jacksonville, Miami, Orlando, Sarasota, Sunrise, Tampa
  "537", "327", "145", "1244", "207", "042",
  # GA: Atlanta
  "257",
  # IL: Bolingbrook, Schaumburg
  "170", "210",
  # IN: Fishers
  "536",
  # KS: Merriam
  "374",
  # MA: Stoughton
  "158",
  # MD: Baltimore, College Park
  "152", "411",
  # MI: Canton
  "026",
  # MN: Minneapolis
  "212",
  # MO: St. Louis
  "410",
  # NC: Charlotte
  "067",
  # NJ: Elizabeth, Paramus
  "154", "409",
  # NV: Las Vegas
  "462",
  # NY: Brooklyn, Long Island, Syracuse
  "921", "156", "1129",
  # OH: Columbus, West Chester
  "511", "175",
  # OK: Tulsa
  "1309",
  # OR: Portland
  "028",
  # PA: Conshohocken, Pittsburgh, South Philadelphia
  "211", "153", "215",
  # TX: Frisco, Grand Prairie, Houston, Live Oak, McAllen-Pharr, Rockwall, Round Rock,
  # University Park, Webster
  "183", "535", "379", "570", "1100", "1013", "027", "1099", "1253",
  # UT: Draper
  "103",
  # VA: Chantilly, Norfolk, Woodbridge
  "1130", "569", "168",
  # WA: Renton
  "488",
  # WI: Oak Creek
  "560",
]

# Site hostname (delegated subdomain: add the NS records from `terraform output name_servers` at the parent DNS host).
domain_name     = "pricepulse.hoangmnguyen.com"
neon_org_id     = "org-little-hill-22275258"
domain_attached = true
