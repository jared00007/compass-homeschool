"""SQLite storage layer.

One `Database` object wraps a connection and exposes typed-ish repository
methods. Every method that writes commits immediately — this is a single-family,
single-writer app, so there is no benefit to holding transactions open across UI
interactions.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Sequence

from compass import config, subjects

SCHEMA_PATH = Path(__file__).with_name("schema.sql")

# The full life-skills master catalog: (category, title, credit_subject,
# description, materials, active). Written, not agent-generated -- plain,
# casual, kid-facing, matching how Tier 1 lesson content is written.
# `materials` is the short "what you'll need" list the card shows under the
# story. `active` is only a *default* for a brand-new checklist -- the
# original 15 start unlocked so a fresh family isn't staring at an empty
# page, the rest start locked so a year's worth of content doesn't land on
# the student all at once. A parent can flip either one anytime.
#
# Lives at module level (rather than inline in `seed_life_skills`) so
# `_backfill_life_skill_content`/`_backfill_life_skill_catalog` can share the
# same source of truth -- a checklist seeded before this text (or before the
# catalog grew) needs the same content, not a second copy that can drift.
LIFE_SKILL_CATALOG: Sequence[tuple[str, str, str, str, str, bool]] = (
    ("Money", "Build and follow a monthly budget", "occupational_education",
     "Figure out what money's coming in and what's going out, then make a "
     "simple plan so you don't run out before the month does. Set some "
     "categories, guess your spending, then check back and see how close "
     "you got.",
     "pencil and paper (or a spreadsheet), one real month of numbers", True),
    ("Money", "Open and reconcile a bank account", "occupational_education",
     "You'll open a real account (a parent's on it too) and learn to check "
     "it against your own math -- what you think you have vs. what the "
     "bank says you have. Catching the difference is the actual skill.",
     "a parent, ID, ~$20 to open with", True),
    ("Money", "Understand a paycheck: gross, net, withholding", "occupational_education",
     "A paycheck has two numbers that matter: what you earned and what you "
     "actually get to keep. Work through a sample stub and figure out "
     "where the rest of it goes.",
     "a sample pay stub, a calculator", True),
    ("Cooking", "Plan and cook a full meal for the family", "health",
     "Pick a meal, shop for it (or use what's in the kitchen), and cook "
     "the whole thing start to finish -- timing included, so everything's "
     "ready at the same time.",
     "a recipe, a grocery run, about 90 minutes", True),
    ("Cooking", "Read nutrition labels and plan a balanced week", "health",
     "Nutrition labels look like a wall of numbers until you know which "
     "three or four actually matter. Use them to plan a week of meals "
     "that aren't just convenient -- that are actually decent for you.",
     "a few labels from the pantry, a week's meal list", True),
    ("Cooking", "Kitchen safety and safe food handling", "health",
     "The stuff that keeps you from getting sick or hurt: washing hands "
     "right, not cross-contaminating raw meat, knowing when food's gone "
     "bad, and using a knife without losing a finger.",
     "a kitchen, a parent watching once", True),
    ("Vehicle", "Check and top off oil, coolant, washer fluid", "occupational_education",
     "The three fluids you should check before anyone tells you your car's "
     "in trouble. Takes ten minutes and can save you a much worse day "
     "later.",
     "the owner's manual, 10 minutes, the car", True),
    ("Vehicle", "Check tire pressure and change a tire", "occupational_education",
     "Two skills in one: reading a tire gauge so you know when a tire's "
     "actually low, and swapping one out on the side of the road if you "
     "have to.",
     "a tire gauge, the spare, the jack and lug wrench", True),
    ("Vehicle", "Jump-start a vehicle safely", "occupational_education",
     "A dead battery isn't a big deal if you know which cable goes where, "
     "and in what order. Get it wrong and you can actually fry something "
     "-- that's why the order matters.",
     "jumper cables, a second running car", True),
    ("Communication", "Write a clear, polite email to an adult", "language",
     "Emails to teachers, coaches, or businesses have their own rules -- "
     "not too casual, not stiff either, and always saying exactly what "
     "you need in the first two lines.",
     "a real email to send, 15 minutes", True),
    ("Communication", "Make a phone call to schedule an appointment", "language",
     "An actual phone call, not a text. Practice saying who you are, what "
     "you need, and getting a real time booked -- without freezing up.",
     "a real place to call, your calendar", True),
    ("Communication", "Introduce yourself and shake hands", "health",
     "Look someone in the eye, say your name clearly, and shake hands "
     "like you mean it. Small thing, but it's the first impression every "
     "single time.",
     "a person to practice on", True),
    ("Home", "Do laundry start to finish", "occupational_education",
     "Sorting, washing, drying, folding -- the whole loop, no help. "
     "Including not turning anyone's white shirt pink.",
     "a full hamper, the washer and dryer", True),
    ("Home", "Basic first aid and when to call for help", "health",
     "Cuts, burns, sprains -- what you can handle yourself, and where "
     "the line is where you stop and call 911 or a parent instead.",
     "a first aid kit", True),
    ("Home", "Read a map and navigate without GPS", "social_studies",
     "Your phone dies, or you're somewhere with no signal -- can you "
     "still get where you're going with an actual map? That's the whole "
     "skill.",
     "a paper map or atlas, a real trip to plan", True),
    # -- unlocked later, at the parent's pace --------------------------------
    ("Money", "Compare prices and figure out the better deal", "occupational_education",
     "Bigger isn't always cheaper. Check the unit price (price per ounce, "
     "per item) so you can actually tell which one's the better deal, not "
     "just which one looks like it.",
     "a store receipt or two products to compare", False),
    ("Money", "Understand credit, debit, and what interest costs you", "occupational_education",
     "The difference between spending money you have and money you're "
     "borrowing, and why a credit card that isn't paid off costs you extra "
     "every month it sits there.",
     "a sample statement or two", False),
    ("Cooking", "Grocery shop on a set budget", "health",
     "Given a list and a dollar amount, get everything on it without going "
     "over. Real math, done in a real store, under real pressure.",
     "a grocery list, a set budget, a store trip", False),
    ("Cooking", "Use the oven and stovetop safely without supervision", "health",
     "Preheating, timers, not walking away from something on the burner, "
     "and what to do if something starts smoking. The stuff that turns "
     "'can microwave a burrito' into 'can actually cook.'",
     "the kitchen, something simple to bake or saute", False),
    ("Vehicle", "Read the dashboard warning lights", "occupational_education",
     "Which lights mean 'pull over now,' which mean 'get it looked at this "
     "week,' and which are just a reminder. Guessing wrong in either "
     "direction is expensive.",
     "the owner's manual (has a full light key), the car", False),
    ("Vehicle", "Fill the tank and check tire tread", "occupational_education",
     "Pumping your own gas, and a fast way to tell if a tire's actually "
     "worn out (the penny test) instead of just eyeballing it.",
     "a car needing gas, a penny", False),
    ("Communication", "Handle a disagreement without it becoming a fight", "health",
     "Say what's actually bothering you without yelling, and actually "
     "listen to the other side before responding. Harder than it sounds, "
     "and worth practicing on purpose.",
     "a real (small) disagreement to work through", False),
    ("Communication", "Explain something you know to someone who doesn't", "language",
     "Pick something you're actually good at and teach it to someone in "
     "five minutes, out loud, without notes. Shows whether you really "
     "understand it or just recognize it.",
     "a topic you know well, a listener", False),
    ("Home", "Basic repairs: tighten, patch, and use the right tool", "occupational_education",
     "A wobbly hinge, a loose screw, a small hole in drywall -- the stuff "
     "that doesn't need a professional, just a screwdriver and knowing "
     "which one.",
     "a screwdriver set, whatever around the house actually needs fixing", False),
    ("Home", "Sew a button and patch a small tear", "occupational_education",
     "The two most common clothing repairs, both doable by hand in under "
     "ten minutes once you know the moves.",
     "needle, thread, a button or torn item", False),
    ("Digital Life", "Lock down your privacy settings", "occupational_education",
     "Go through what's actually public on your accounts vs. what you "
     "think is private, and fix the gap. Most of it defaults to more open "
     "than people realize.",
     "your actual accounts, a parent to check the settings with", False),
    ("Digital Life", "Spot a scam or phishing attempt", "occupational_education",
     "The red flags in a fake text, email, or DM asking for money, a "
     "password, or a click -- and what to do instead of clicking.",
     "a few real examples (a parent likely has some)", False),
    ("Digital Life", "Manage your own passwords safely", "occupational_education",
     "Not reusing the same password everywhere, and using a password "
     "manager instead of memorizing (or writing down) two dozen of them.",
     "your accounts, a password manager app", False),
    # -- the rest of the catalog: 150+ total, so a full school year has
    # somewhere to go. All locked by default -- same reasoning as above.
    ("Money", "Set a savings goal and actually hit it", "occupational_education",
     "Pick something real you want, figure out how much it costs, and save "
     "toward it in chunks instead of just wishing for it. The tracking is "
     "the skill, not the wanting.",
     "a savings goal, a place to track progress (jar, app, spreadsheet)", False),
    ("Money", "Split a bill fairly", "occupational_education",
     "Figure out who owes what when a group buys something together -- "
     "tip, tax, and uneven orders included. Doing it in your head, not "
     "just hoping it works out.",
     "a real receipt, a calculator", False),
    ("Money", "Understand taxes on a paycheck", "occupational_education",
     "Where federal, state, and payroll tax actually go, and why your "
     "first paycheck is smaller than you expected.",
     "a sample pay stub", False),
    ("Money", "Negotiate a price", "occupational_education",
     "Ask for a better price on something real -- a yard sale item, a "
     "used bike, a phone repair -- and actually go through with it "
     "instead of just paying the sticker price.",
     "something real to negotiate on", False),
    ("Money", "Spot a bad financial deal", "occupational_education",
     "Payday loans, 'buy now pay later,' extended warranties -- the "
     "offers that sound convenient but cost way more than they're worth "
     "once you do the math.",
     "a real ad or offer to break down", False),
    ("Money", "Read a receipt and catch a mistake", "occupational_education",
     "Check a real receipt against what you actually bought. Overcharges "
     "and double-scans happen more than you'd think, and nobody catches "
     "them if you don't look.",
     "a store receipt", False),
    ("Money", "Understand insurance basics", "occupational_education",
     "What a deductible and a premium actually are, using a real example "
     "-- car, health, or renters insurance, whichever's easiest to get a "
     "sample of.",
     "a sample insurance policy or quote", False),
    ("Money", "Keep savings separate from spending money", "occupational_education",
     "Keep 'money I'm saving' physically apart from 'money I might "
     "spend' so it doesn't quietly disappear. The separation is the "
     "whole trick.",
     "a second account or a labeled envelope/jar", False),
    ("Money", "Understand what a subscription actually costs over a year", "occupational_education",
     "Add up what a $10/month app really costs across 12 months, and "
     "decide honestly whether it's worth it once you see the real "
     "number.",
     "a list of your own or the family's subscriptions", False),
    ("Money", "Donate or give away something thoughtfully", "occupational_education",
     "Pick a cause or a person, decide how much time or money makes "
     "sense, and actually follow through -- giving well is its own "
     "skill, not just an impulse.",
     "something to give, somewhere to give it", False),
    ("Cooking", "Bake something from scratch", "health",
     "No box mix -- measure your own flour, sugar, and leavening, and "
     "get the ratios right. Baking punishes guessing more than cooking "
     "does.",
     "a from-scratch recipe, real baking ingredients", False),
    ("Cooking", "Cook for a dietary restriction", "health",
     "Make a full meal that's actually gluten-free, vegetarian, or "
     "allergy-safe for someone real -- not just skipping the obvious "
     "thing, but knowing what else has it hidden in it.",
     "a recipe, someone with a real restriction to cook for", False),
    ("Cooking", "Use a knife correctly for real prep", "health",
     "The claw grip, a rocking chop, and enough control to dice an "
     "onion without a single close call.",
     "a chef's knife, a cutting board, an onion or two", False),
    ("Cooking", "Meal prep for the week", "health",
     "Cook multiple servings in one session and portion them out, so "
     "the rest of the week doesn't depend on cooking from scratch every "
     "night.",
     "a recipe that scales, containers", False),
    ("Cooking", "Grill something safely", "health",
     "Light it, control the heat, and cook meat to an actual safe "
     "temperature instead of guessing by how it looks.",
     "a grill, a meat thermometer, something to grill", False),
    ("Cooking", "Make a proper cup of something hot", "health",
     "Coffee, tea, or hot chocolate done right instead of however's "
     "fastest -- ratios, temperature, and timing all actually matter.",
     "coffee/tea, a kettle or maker", False),
    ("Cooking", "Understand food expiration vs. 'best by'", "health",
     "Which dates actually mean 'don't eat this' and which just mean "
     "'not at its best' -- so the fridge doesn't get emptied over "
     "nothing, or kept full of something risky.",
     "a few items from your own fridge/pantry", False),
    ("Cooking", "Host a small meal for guests", "health",
     "Plan the menu, time it so everything's ready together, and "
     "actually serve people -- the hosting part is as much a skill as "
     "the cooking.",
     "a menu, real guests (even just family)", False),
    ("Cooking", "Preserve or store food properly", "health",
     "Freezing, proper fridge storage, or a simple canning/pickling "
     "project -- keeping food good longer instead of tossing it.",
     "food to preserve, containers or jars", False),
    ("Cooking", "Cook a meal on a camp stove or over a fire", "health",
     "No kitchen -- just a burner or open flame, and a meal that "
     "actually works with that limitation.",
     "a camp stove or fire pit, simple ingredients", False),
    ("Vehicle", "Parallel park", "occupational_education",
     "The maneuver everyone claims to hate because nobody actually "
     "practices it. Cones or real spots, doesn't matter -- just get it "
     "consistent.",
     "a car, a space to practice (cones optional)", False),
    ("Vehicle", "Understand your car insurance and what it covers", "occupational_education",
     "What's actually covered if something goes wrong, what your "
     "deductible means in a real dollar amount, and who to call first.",
     "the family's insurance card/policy", False),
    ("Vehicle", "Know what to do after a minor accident", "occupational_education",
     "The actual steps -- safety first, information exchange, photos, "
     "who you call -- worked through before you ever need them for "
     "real.",
     "nothing but a walkthrough of the steps", False),
    ("Vehicle", "Wash and detail a car properly", "occupational_education",
     "Not just a quick hose-down -- actually getting it clean, inside "
     "and out, without leaving swirl marks or missing the wheels.",
     "soap, sponge/mitt, a hose or car wash", False),
    ("Vehicle", "Understand basic dashboard maintenance reminders", "occupational_education",
     "Oil change intervals, mileage-based service, and how to actually "
     "track when the next one's due instead of waiting for something "
     "to break.",
     "the car's manual or maintenance record", False),
    ("Vehicle", "Load and secure cargo safely", "occupational_education",
     "Tie down or properly load something in a trunk or truck bed so "
     "it doesn't shift, fall out, or become a hazard at speed.",
     "cargo to move, straps or rope", False),
    ("Vehicle", "Drive safely in bad weather", "occupational_education",
     "What actually changes about how you drive in rain, snow, or ice "
     "-- following distance, braking, and when to just not go.",
     "the conversation, and real practice when conditions allow, with a parent", False),
    ("Vehicle", "Understand what 'totaled' means and basic car value", "occupational_education",
     "How an insurance company decides a car isn't worth fixing, and "
     "roughly how to tell what a car's actually worth before buying or "
     "selling one.",
     "a real listing or two to look at values", False),
    ("Communication", "Write a resume", "language",
     "Even with no job history yet -- school, volunteering, and life "
     "skills earned right here all count. The format and honesty both "
     "matter.",
     "a computer, a list of your own experience", False),
    ("Communication", "Handle a job interview", "language",
     "Answer real questions out loud, without reading off notes, for "
     "something you'd actually apply for.",
     "a parent or adult to run a practice interview", False),
    ("Communication", "Give constructive feedback without being harsh", "language",
     "Tell someone something isn't working without making them feel "
     "attacked -- specific, kind, and actually useful instead of vague "
     "or brutal.",
     "a real situation to give feedback on", False),
    ("Communication", "Apologize for real, not just say sorry", "health",
     "Own what you actually did, without an excuse attached, and mean "
     "it. The difference between a real apology and a reflex is "
     "obvious to everyone but the person saying it.",
     "a real moment when it's needed", False),
    ("Communication", "Ask for help when you actually need it", "health",
     "Say out loud that you're stuck, specifically, instead of quietly "
     "struggling or pretending you've got it. Harder than it sounds "
     "for a lot of people.",
     "a real situation where you're stuck", False),
    ("Communication", "Speak up in a group without waiting to be asked", "language",
     "Say your actual opinion in a group setting -- family, class, "
     "team -- instead of just going along with whatever's already "
     "been said.",
     "a real group conversation", False),
    ("Communication", "Write a thank-you note", "language",
     "A real one, specific to what you're thanking someone for, not a "
     "generic line. Handwritten if you can manage it.",
     "paper and a pen, a real reason to write one", False),
    ("Communication", "De-escalate a tense conversation", "health",
     "Notice when a conversation is heating up and actually bring the "
     "temperature down instead of adding to it.",
     "nothing but the moment it's needed", False),
    ("Home", "Deep clean a room start to finish", "occupational_education",
     "Not a quick tidy -- actually clean, including the parts nobody "
     "checks: baseboards, under furniture, behind doors.",
     "cleaning supplies, a room that needs it", False),
    ("Home", "Plan and pack for a trip", "occupational_education",
     "Make a real packing list for a real trip and actually stick to "
     "it -- nothing forgotten, nothing overpacked.",
     "a real trip to pack for", False),
    ("Home", "Organize a closet or drawer system that actually holds", "occupational_education",
     "Not a one-time cleanup -- a system that's still working a month "
     "later, because the setup made it easy to keep up.",
     "a closet or drawer, storage bins if needed", False),
    ("Home", "Take care of a pet's full needs for a week", "occupational_education",
     "Feeding, walking, cleanup, and attention, solo, for a real week "
     "-- not just the fun parts.",
     "a real pet (family's or a neighbor's), a full week", False),
    ("Home", "Water and care for houseplants or a garden bed", "occupational_education",
     "Keep something alive on purpose for a season -- knowing how much "
     "water and light it actually needs, not guessing.",
     "a plant or garden bed", False),
    ("Home", "Set up and troubleshoot a piece of home tech", "occupational_education",
     "A new WiFi router, smart device, or streaming setup -- installed "
     "and working, including fixing it when it doesn't connect the "
     "first time.",
     "a real device to set up", False),
    ("Home", "Change a light fixture or fix a simple electrical issue", "occupational_education",
     "Swap a light fixture, replace an outlet cover, or reset a "
     "breaker -- the safe, simple stuff that doesn't need an "
     "electrician, with power off first.",
     "a screwdriver, a parent supervising, power off at the breaker", False),
    ("Home", "Plan and cook for a family gathering or holiday", "occupational_education",
     "Take real ownership of one dish or the whole meal for an actual "
     "gathering, including the planning and timing, not just the "
     "cooking.",
     "a real gathering to cook for", False),
    ("Home", "Keep a home maintenance calendar", "occupational_education",
     "Track the stuff that needs doing on a schedule -- furnace "
     "filters, smoke detector batteries, gutter cleaning -- so it's "
     "not forgotten until something breaks.",
     "a calendar or planner, the house's actual maintenance needs", False),
    ("Home", "Move furniture safely without hurting yourself or the floor", "occupational_education",
     "Proper lifting technique, and actually protecting the floor -- "
     "sliders, blankets, or just enough people to carry it right.",
     "furniture to move, a second person if it's heavy", False),
    ("Digital Life", "Back up your important files and photos", "occupational_education",
     "Actually have a second copy somewhere -- cloud or external drive "
     "-- so losing a phone or laptop doesn't mean losing everything on "
     "it.",
     "your device, a cloud account or external drive", False),
    ("Digital Life", "Understand what you're agreeing to before you click accept", "occupational_education",
     "Skim a real terms-of-service or permissions request and "
     "understand roughly what it's actually asking for, instead of "
     "clicking through blind.",
     "a real app install or account signup", False),
    ("Digital Life", "Manage screen time on purpose, not by accident", "occupational_education",
     "Set your own limits on something and actually stick to them for "
     "a week, instead of just noticing afterward how much time went "
     "by.",
     "a phone or app with screen-time tracking", False),
    ("Digital Life", "Build something simple with code", "occupational_education",
     "A basic website, a small script, or a simple game -- something "
     "that actually runs, built from real instructions, not just "
     "copy-pasted.",
     "a computer, a beginner coding tutorial", False),
    ("Digital Life", "Understand how your data gets used online", "occupational_education",
     "What a company actually does with your searches, location, and "
     "purchase history -- and why 'free' apps aren't really free.",
     "a real app's privacy policy or settings page", False),
    ("Digital Life", "Manage a group chat or online community respectfully", "occupational_education",
     "Handle a disagreement, a rule-breaker, or just normal group "
     "dynamics in a chat or server without it turning into a mess.",
     "a real group chat you're part of", False),
    ("Digital Life", "Evaluate whether an online source is trustworthy", "occupational_education",
     "Check who wrote something, why, and whether it's backed by "
     "anything real before believing or sharing it.",
     "a real article or post to check", False),
    ("Digital Life", "Set healthy boundaries with people online", "occupational_education",
     "Block, mute, or walk away from something online the same way "
     "you'd leave an uncomfortable conversation in person -- and know "
     "it's okay to.",
     "the judgment call, when it's needed", False),
    ("Digital Life", "Understand your digital footprint", "occupational_education",
     "Search your own name and see what's actually out there, then "
     "think about what a stranger -- or a future employer -- would "
     "find.",
     "a device with internet access", False),
    ("Health & Safety", "Learn CPR and choking response", "health",
     "Real hands-on practice, not just watching a video -- what to "
     "actually do in the first minute before help arrives.",
     "a CPR class or certified instructor (many are free/cheap locally)", False),
    ("Health & Safety", "Build a home emergency kit", "health",
     "Water, food, flashlight, first aid, radio -- put together for "
     "real, checked and restocked, not just a vague plan in your head.",
     "a bin, the supply list, a shopping trip", False),
    ("Health & Safety", "Know your family's emergency meeting plan", "health",
     "Where to go and who to call if you're separated during an "
     "emergency -- fire, earthquake, or just a bad day gone sideways.",
     "a conversation with the family, written down somewhere", False),
    ("Health & Safety", "Understand your own allergies and how to manage them", "health",
     "What you're actually allergic to, what happens if exposed, and "
     "what to do about it -- including carrying and using an EpiPen if "
     "that applies to you.",
     "your actual medical info, an EpiPen if prescribed", False),
    ("Health & Safety", "Practice fire safety and know two ways out of every room", "health",
     "Actually walk it -- two real exits from your bedroom, and a plan "
     "for what happens if the main one's blocked.",
     "your own house, a walkthrough", False),
    ("Health & Safety", "Learn to swim well enough to be safe in open water", "health",
     "Not just float -- tread water, swim a real distance, and know "
     "your own limits in a lake, river, or ocean.",
     "access to a pool, lake, or swim lessons", False),
    ("Health & Safety", "Understand basic mental health warning signs -- in yourself and others", "health",
     "What actually counts as 'this isn't just a bad day' -- and who "
     "to tell if you notice it in yourself or a friend.",
     "the conversation, ideally with a parent or counselor", False),
    ("Health & Safety", "Get a full night's sleep on purpose for a week", "health",
     "Track it and actually protect it -- a real bedtime, no scrolling "
     "in bed, and notice what changes when you're not running on six "
     "hours.",
     "a way to track sleep (app or notebook)", False),
    ("Health & Safety", "Learn safe sun and heat exposure habits", "health",
     "Sunscreen that actually works, hydration, and knowing the real "
     "signs of heat exhaustion before it's a problem.",
     "sunscreen, water, a hot day to be smart about", False),
    ("Health & Safety", "Know how to handle a minor illness without panicking", "health",
     "A cold, a stomach bug, a fever -- what actually needs a doctor "
     "and what just needs rest, fluids, and time.",
     "a thermometer, basic over-the-counter guidance from a parent", False),
    ("Health & Safety", "Practice situational awareness in public", "health",
     "Notice exits, notice people, keep your head up instead of "
     "buried in a phone -- the boring habit that actually matters if "
     "something goes wrong.",
     "any public outing", False),
    ("Health & Safety", "Learn to safely use common household chemicals", "health",
     "Which cleaning products should never be mixed, how to read a "
     "warning label, and proper ventilation -- the stuff that turns "
     "'cleaning' into a hospital visit if ignored.",
     "household cleaning products, their labels", False),
    ("Time & Organization", "Keep a calendar you actually check", "occupational_education",
     "Every commitment, appointment, and deadline in one place -- and "
     "a real habit of looking at it, not just writing things down and "
     "forgetting.",
     "a planner or calendar app", False),
    ("Time & Organization", "Build a morning routine that actually works", "occupational_education",
     "Timed, tested, and adjusted until you're consistently out the "
     "door on time without a last-minute scramble.",
     "a clock, a week of mornings to test it", False),
    ("Time & Organization", "Break a big project into a real plan", "occupational_education",
     "Take something that feels overwhelming and split it into steps "
     "with actual deadlines, instead of starting the night before it's "
     "due.",
     "a real project or assignment", False),
    ("Time & Organization", "Practice saying no to protect your own time", "occupational_education",
     "Turn down a request you don't actually have room for, politely "
     "but clearly, instead of overcommitting and resenting it later.",
     "a real request to decline", False),
    ("Time & Organization", "Set and track a personal goal for a month", "occupational_education",
     "Something measurable, checked weekly, adjusted if it's not "
     "working -- not just a vague resolution you forget by day three.",
     "a goal, a way to track it", False),
    ("Time & Organization", "Declutter and maintain a workspace", "occupational_education",
     "A desk or study space that's actually set up to help you focus, "
     "kept that way on purpose, not cleaned once and left to pile up "
     "again.",
     "a desk or workspace", False),
    ("Time & Organization", "Manage multiple deadlines at once without missing one", "occupational_education",
     "A real week with more than one thing due, tracked and "
     "prioritized so nothing slips through.",
     "a real set of overlapping deadlines (school, chores, etc.)", False),
    ("Time & Organization", "Practice a consistent bedtime routine", "occupational_education",
     "Wind down the same way most nights -- screens off, same rough "
     "time -- and notice what it does to how the next day goes.",
     "a week to test it", False),
    ("Time & Organization", "Track your own spending or time for two weeks", "occupational_education",
     "Write down every dollar spent or every hour used for two real "
     "weeks, then actually look at the pattern -- most people are "
     "surprised.",
     "a notebook or app, two weeks", False),
    ("Time & Organization", "Plan a full free day well", "occupational_education",
     "A day with nothing scheduled, planned on purpose instead of "
     "drifting through it -- proof that 'free time' and 'wasted time' "
     "aren't the same thing.",
     "one real free day", False),
    ("Work & Career", "Do a full shift of real work for pay", "occupational_education",
     "Babysitting, yard work, a real job -- start to finish, showing "
     "up on time and seeing it through, for actual money.",
     "a real paid task or job", False),
    ("Work & Career", "Practice basic workplace etiquette", "occupational_education",
     "Showing up on time, communicating if you're running late, and "
     "how to actually talk to a boss or supervisor.",
     "a real or simulated work setting", False),
    ("Work & Career", "Explore three different careers seriously", "occupational_education",
     "Not just 'that sounds cool' -- actual research into what the job "
     "pays, what it takes to get there, and what a normal day looks "
     "like.",
     "internet access, maybe an informational interview", False),
    ("Work & Career", "Write a cover letter or introduction email for an opportunity", "occupational_education",
     "A real one, for something you'd actually apply to -- a job, a "
     "volunteer spot, a program.",
     "a real opportunity to apply for", False),
    ("Work & Career", "Understand how to read a job posting", "occupational_education",
     "What's actually required vs. nice-to-have, and how to tell if a "
     "posting is legitimate or a scam.",
     "a few real job postings", False),
    ("Work & Career", "Learn spreadsheet basics", "occupational_education",
     "Enter data, use a simple formula, sort a list -- the baseline "
     "spreadsheet skill almost every job eventually needs.",
     "a computer with spreadsheet software", False),
    ("Work & Career", "Practice professional phone and email tone", "occupational_education",
     "The difference between how you text a friend and how you email "
     "an employer -- and why mixing them up costs you.",
     "a real email or call to make", False),
    ("Work & Career", "Volunteer for a real cause and track the hours", "occupational_education",
     "Actual volunteer work, logged honestly, for something you care "
     "about -- not just for the resume line.",
     "a local volunteer opportunity", False),
    ("Work & Career", "Learn what an entrepreneur actually does day to day", "occupational_education",
     "Talk to or research someone who runs their own business -- past "
     "the highlight reel, into what a normal Tuesday looks like for "
     "them.",
     "an interview or solid research", False),
    ("Work & Career", "Understand your rights as a young worker", "occupational_education",
     "What hours you're legally allowed to work, what breaks you're "
     "owed, and who to tell if something's actually wrong.",
     "internet access (state labor department site)", False),
    ("Work & Career", "Practice public speaking to a real audience", "occupational_education",
     "A speech, a presentation, or just standing up and talking to "
     "more than five people without notes -- fear included.",
     "a real audience, even a small one", False),
    ("Work & Career", "Build a simple personal budget tied to a real income", "occupational_education",
     "Once there's actual money coming in -- allowance, a job, gifts "
     "-- track it against a real plan instead of spending as it "
     "arrives.",
     "real income, a budget tool", False),
    ("Civic & Legal", "Understand how local government actually works", "social_studies",
     "Who your mayor, city council, or county officials are, and what "
     "they actually control versus what's decided at the state or "
     "federal level.",
     "internet access, your local government's website", False),
    ("Civic & Legal", "Attend or watch a real public meeting", "social_studies",
     "A city council meeting, a school board meeting -- see how "
     "decisions that affect your actual town get made, in real time.",
     "a local meeting (many are livestreamed)", False),
    ("Civic & Legal", "Understand your rights if stopped by police", "social_studies",
     "What you're required to do, what you're not, and how to stay "
     "calm and safe through it -- a real, calm conversation, not just "
     "a Hollywood version.",
     "a conversation with a parent, maybe a real resource/pamphlet", False),
    ("Civic & Legal", "Register to vote as soon as you're eligible", "social_studies",
     "Know the process before you're actually old enough, so it's not "
     "a scramble the week of an election you care about.",
     "internet access, your state's voter registration site", False),
    ("Civic & Legal", "Understand a basic contract before signing anything", "social_studies",
     "What you're actually agreeing to in a phone plan, a lease, a gym "
     "membership -- reading past the first page.",
     "a real sample contract or agreement", False),
    ("Civic & Legal", "Learn what happens in small claims court", "social_studies",
     "How a normal person actually resolves a real dispute -- a "
     "deposit not returned, a bad repair job -- without a lawyer.",
     "internet access, your local court's info", False),
    ("Civic & Legal", "Understand jury duty and why it matters", "social_studies",
     "What it actually is, why it's not something to dodge, and what "
     "happens if you're called.",
     "the conversation/research", False),
    ("Civic & Legal", "Know the basics of your state's driving laws", "social_studies",
     "Not just how to drive -- what's actually legal: phone use, "
     "seatbelt law, what a ticket costs and does to insurance.",
     "your state's driver's handbook", False),
    ("Civic & Legal", "Understand how a tax return works, even before you file one", "social_studies",
     "What a W-2 is, roughly what a return means, and why some people "
     "get money back and others owe -- walked through with real "
     "numbers.",
     "a sample W-2 or tax form", False),
    ("Civic & Legal", "Participate in a community decision or local issue", "social_studies",
     "Speak at a meeting, sign a real petition, or write to a local "
     "official about something you actually care about.",
     "a real local issue", False),
    ("Outdoor & Wilderness", "Plan and go on a real hike", "occupational_education",
     "Pick the trail, check the weather, pack the right gear, and "
     "actually navigate it -- planning included, not just walking.",
     "a trail, weather check, day pack", False),
    ("Outdoor & Wilderness", "Set up a tent and camp overnight", "occupational_education",
     "Pitch it correctly, pack the right gear, and spend a real night "
     "outside -- not just in the backyard.",
     "a tent, camping gear, a campsite", False),
    ("Outdoor & Wilderness", "Build and safely put out a campfire", "occupational_education",
     "Start one without lighter fluid, keep it controlled, and put it "
     "out completely -- cold to the touch, not just no visible flame.",
     "a legal fire pit, wood, water or dirt to douse it", False),
    ("Outdoor & Wilderness", "Read a trail map and use a compass", "occupational_education",
     "No phone -- find your way using an actual paper map and compass, "
     "and know how to get back if you're turned around.",
     "a paper map, a compass", False),
    ("Outdoor & Wilderness", "Identify poisonous plants in your area", "health",
     "Poison ivy/oak, and anything else actually dangerous locally -- "
     "know it well enough to avoid it on sight.",
     "a local plant guide", False),
    ("Outdoor & Wilderness", "Purify water in the outdoors", "health",
     "Filter or treat water from a natural source well enough to "
     "actually drink it safely, using a real filter or tablets.",
     "a water filter or purification tablets, a natural water source", False),
    ("Outdoor & Wilderness", "Fish or forage responsibly", "occupational_education",
     "Catch something real (with a license if required) or forage "
     "something edible you've correctly identified -- know the rules, "
     "not just the how.",
     "fishing gear or a foraging guide, local regulations", False),
    ("Outdoor & Wilderness", "Handle basic outdoor first aid", "health",
     "A blister, a sprain, a bee sting, out in the field, without a "
     "fully stocked medicine cabinet nearby.",
     "a basic outdoor first aid kit", False),
    ("Outdoor & Wilderness", "Understand weather signs and when to turn back", "health",
     "Read the sky and conditions well enough to make the call to head "
     "back before a real problem starts.",
     "an outdoor trip where conditions are worth watching", False),
    ("Outdoor & Wilderness", "Leave no trace on a real trip", "occupational_education",
     "Pack out everything, including what most people leave behind, "
     "and leave a site exactly like you found it -- or better.",
     "a real outdoor outing, trash bags", False),
    ("Social & Etiquette", "Host or co-host a real gathering", "health",
     "Plan it, invite people, and actually run it -- from a small "
     "hangout to something bigger, hosting is its own skill.",
     "a real event to plan", False),
    ("Social & Etiquette", "Write and send real invitations", "health",
     "For a real event -- clear on the details, sent with enough "
     "notice, and actually followed up on.",
     "an event, a way to send invites", False),
    ("Social & Etiquette", "Practice good table manners at a real meal", "health",
     "Not just 'don't chew with your mouth open' -- how to actually "
     "navigate a sit-down meal, including one that's a little formal.",
     "a real sit-down meal", False),
    ("Social & Etiquette", "Be a good guest at someone else's home", "health",
     "Bring something, help clean up, know when it's time to leave -- "
     "the unwritten rules that make people want to invite you back.",
     "a real visit to someone else's home", False),
    ("Social & Etiquette", "Navigate a disagreement with a friend without losing the friendship", "health",
     "Say what's actually bothering you, hear them out, and come out "
     "the other side still friends -- a real, specific conflict, not a "
     "hypothetical.",
     "a real disagreement, when one comes up", False),
    ("Social & Etiquette", "Practice active listening in a real conversation", "health",
     "Actually listen instead of just waiting for your turn to talk -- "
     "and prove it by summarizing back what someone said.",
     "a real conversation partner", False),
    ("Social & Etiquette", "Handle rejection or disappointment gracefully", "health",
     "Not getting picked, not getting the answer you wanted -- react "
     "in a way you'd be fine with someone seeing.",
     "a real disappointment, when one happens", False),
    ("Social & Etiquette", "Include someone who's being left out", "health",
     "Notice it happening in a real group setting and actually do "
     "something -- not a lecture, just an action.",
     "a real group setting", False),
    ("Social & Etiquette", "Practice appropriate humor and know when to dial it back", "health",
     "Read a room well enough to know when a joke lands and when it "
     "doesn't -- and adjust in real time.",
     "a real social setting", False),
    ("Social & Etiquette", "Navigate a family conflict respectfully", "health",
     "Disagree with a parent or sibling on something real without it "
     "becoming a blowout -- state your case, actually listen, find a "
     "landing spot.",
     "a real family disagreement, when one comes up", False),
    ("Yard & Home Maintenance", "Mow a lawn correctly and safely", "occupational_education",
     "Real technique -- pattern, height, safety around obstacles -- "
     "not just pushing it around randomly.",
     "a mower, a lawn", False),
    ("Yard & Home Maintenance", "Rake and bag leaves or yard debris", "occupational_education",
     "A full yard, done properly, including where the bags/debris "
     "actually need to go afterward.",
     "a rake, bags, a yard", False),
    ("Yard & Home Maintenance", "Trim hedges or bushes with hand tools", "occupational_education",
     "Shape something on purpose, safely, without butchering it -- and "
     "clean up after.",
     "hand shears, a hedge or bush", False),
    ("Yard & Home Maintenance", "Clean out gutters", "occupational_education",
     "Actually clear them, safely, with someone spotting the ladder -- "
     "a job most people put off until it's a real problem.",
     "a ladder, gloves, a spotter", False),
    ("Yard & Home Maintenance", "Pressure wash a surface", "occupational_education",
     "Driveway, deck, or siding -- done right, without gouging wood or "
     "blasting mulch out of a bed.",
     "a pressure washer, the surface", False),
    ("Yard & Home Maintenance", "Plant something and keep it alive for a season", "occupational_education",
     "A tree, a garden bed, a few pots -- planted correctly and "
     "actually tended, not just planted and forgotten.",
     "plants, soil, tools", False),
    ("Yard & Home Maintenance", "Shovel snow or handle winter yard prep safely", "occupational_education",
     "Real technique so it doesn't wreck your back, plus knowing when "
     "ice makes it not worth doing alone.",
     "a shovel, snow (seasonal)", False),
    ("Yard & Home Maintenance", "Do a basic seasonal home walkthrough", "occupational_education",
     "Check weatherstripping, look for drafts, check the roof and "
     "foundation from the ground -- catching small problems before "
     "they're expensive ones.",
     "a checklist, a walk around the house", False),
    # -- Growing Up: emotional regulation, decision-making, and critical
    # thinking. All locked by default, same as everything past the starter
    # 15 -- a parent picks the pace here more deliberately than anywhere
    # else in the catalog. Credited to health (WA's subject explicitly
    # covers "mental wellbeing," not just physical).
    ("Growing Up", "Understand what's changing in your brain right now", "health",
     "Your brain is still building the part that handles impulse control "
     "and big emotions -- that's not an excuse, it's just how a "
     "13-year-old brain actually works. Learn what's really going on and "
     "why some days feel harder than others for a real reason.",
     "just you and a parent to talk it through", False),
    ("Growing Up", "Build your own feelings vocabulary", "health",
     "Most people only reach for 'fine,' 'mad,' or 'whatever.' Learn more "
     "precise words for what you're actually feeling -- the more exactly "
     "you can name it, the easier it is to do something about it.",
     "a list of feeling words to start from", False),
    ("Growing Up", "Build your own cool-down plan", "health",
     "Figure out what it actually feels like right before things get too "
     "big for you, and build your own specific plan for that exact moment "
     "-- not a generic breathing exercise, one that's actually yours.",
     "some quiet time to think it through with a parent", False),
    ("Growing Up", "The pause before you decide", "health",
     "A real, usable pause to put between an urge and an action -- what "
     "to ask yourself in that moment so the next thing you do is a "
     "decision, not just a reaction.",
     "a couple of real recent examples to walk through", False),
    ("Growing Up", "Weigh a decision before you make it", "health",
     "A simple way to actually think through a choice before making it -- "
     "what your real options are, what happens after each one, and what "
     "you actually want here versus what you want right this second.",
     "a real decision, past or upcoming, to practice on", False),
    ("Growing Up", "What I did isn't who I am", "health",
     "A bad choice is a thing that happened, not a life sentence on your "
     "character. Work through separating the two, so a mistake is "
     "something to fix and move past instead of something to carry "
     "around.",
     "an honest conversation", False),
)

# The Coding Camp master catalog -- same shape and same reasoning as
# LIFE_SKILL_CATALOG: (category, title, credit_subject, description,
# materials, active). Requested directly: "code camp, code games, code use
# cases for a teenager to make it fun" -- every module is framed around
# something he'd actually want to show off or use, not an abstract exercise,
# and most credit occupational_education (career-relevant technical skill,
# same subject Core Life Skills' own catalog leans on) except where a
# module's real work is visual design or working with real numbers.
CODING_MODULE_CATALOG: Sequence[tuple[str, str, str, str, str, bool]] = (
    ("Games You Can Actually Play", "Build a choose-your-own-adventure text game",
     "occupational_education",
     "The player reads a scene, picks an option, and the story branches --  "
     "that's it, that's the whole game. The real skill is tracking what the "
     "player has already done so the story remembers it later.",
     "a laptop, Python (or Scratch for a simpler version)", True),
    ("Games You Can Actually Play", "Make a two-player tic-tac-toe game",
     "occupational_education",
     "A 3x3 grid, two players taking turns, and a check after every move for "
     "three in a row. Small enough to actually finish, real enough to be "
     "proud of.",
     "a laptop, Python or a web-based editor (e.g. replit.com)", True),
    ("Games You Can Actually Play", "Build a quiz game about something you're into",
     "occupational_education",
     "Pick the subject yourself -- a show, a game, a sport, whatever you "
     "actually know a lot about -- then build the thing that asks the "
     "questions and keeps score.",
     "a laptop, a list of at least 10 questions you already know", True),
    ("Games You Can Actually Play", "Add a scoring system and a high-score list",
     "occupational_education",
     "Take a game you already built (yours or the tic-tac-toe/quiz one "
     "above) and bolt on real scorekeeping -- points, a running total, and "
     "a saved list of the best runs.",
     "a laptop, an existing game to extend", False),
    ("Automate Something Annoying", "Write a script that renames a folder of files",
     "occupational_education",
     "Everyone has a folder of photos or downloads named 'IMG_2938.jpg' and "
     "'Untitled(3).pdf'. Write something that cleans up a whole folder at "
     "once, on purpose, instead of doing it one file at a time by hand.",
     "a laptop, a real messy folder to practice on (a copy of one, not the original)", True),
    ("Automate Something Annoying", "Build a countdown timer for something you care about",
     "occupational_education",
     "A trip, a release date, the last day of school -- pick a real date "
     "and build something that tells you exactly how long is left, down to "
     "the day.",
     "a laptop, a real date worth counting down to", True),
    ("Automate Something Annoying", "Write a script that checks a webpage for a change",
     "occupational_education",
     "Pick a page that changes sometimes -- a restock, a price, a schedule "
     "-- and write something that checks it and tells you when it's "
     "different than last time.",
     "a laptop, a real page that actually changes sometimes", False),
    ("Automate Something Annoying", "Build a random decision-maker",
     "occupational_education",
     "What to eat, what to watch, whose turn it is -- build the thing that "
     "settles an actual argument at your house by picking for you.",
     "a laptop, a real list of options worth arguing about", False),
    ("Make Something You Can Show Off", "Build a simple website about something you care about",
     "art_and_music",
     "One page, your own words and layout, about a hobby, a game, a band -- "
     "whatever you'd actually want to show someone. Real design choices: "
     "colors, fonts, what goes first.",
     "a laptop, a text editor, something you actually want to make a page about", True),
    ("Make Something You Can Show Off", "Design and code a digital birthday card",
     "art_and_music",
     "A real person, a real occasion, and a page that does something when "
     "you open it -- an animation, a message that appears, whatever you "
     "want it to do.",
     "a laptop, someone real to make it for", False),
    ("Make Something You Can Show Off", "Make a drawing generator with code",
     "art_and_music",
     "Instead of drawing by hand, write code that draws for you -- shapes, "
     "colors, and patterns that come out a little different every time you "
     "run it.",
     "a laptop, Python with turtle graphics (or p5.js in a browser)", False),
    ("Make Something You Can Show Off", "Build a playlist generator or music trivia game",
     "occupational_education",
     "Pick real songs or artists you actually listen to, then build "
     "something that quizzes you on them or picks a playlist based on a "
     "mood you choose.",
     "a laptop, a real list of songs or artists you know well", False),
    ("How Computers Actually Work", "Explain what happens when you press 'search'",
     "occupational_education",
     "Not code this time -- research and explain, in your own words, the "
     "real steps between typing a search and getting results back. Where "
     "does the request even go?",
     "internet access, something to write the explanation in", True),
    ("How Computers Actually Work", "Build and break a password checker",
     "occupational_education",
     "Write something that scores a password as weak or strong, then "
     "actually try to guess a few 'strong-looking' passwords to see how "
     "fast a computer could do the same.",
     "a laptop", False),
    ("How Computers Actually Work", "Work with a real spreadsheet of data you like",
     "math",
     "Sports stats, game high scores, weather -- pull in a real table of "
     "numbers you actually care about and write something that answers a "
     "real question about it (the average, the highest, how many meet some "
     "condition).",
     "a laptop, a real .csv of numbers you're curious about", False),
    ("How Computers Actually Work", "Debug a program with 5 planted bugs",
     "occupational_education",
     "A parent (or the AI checker) plants five real mistakes in a working "
     "program. Find all five and explain, for each one, what it was "
     "actually doing wrong.",
     "a laptop, a working program to break on purpose", False),
)

# Seed catalog for Big Projects: (project title, vision, steps), where each
# step is (title, description, materials, credit_subject). Written by hand,
# same reasoning as LIFE_SKILL_CATALOG -- plain, casual, kid-facing, and
# ordered because later steps genuinely depend on earlier ones (you can't
# shoot a set you haven't built). The Lego stop-motion film is the first
# entry; more can be added to this tuple as new project ideas are agreed on.
BIG_PROJECT_CATALOG: Sequence[
    tuple[str, str, Sequence[tuple[str, str, str, str, int, int]]]
] = (
    (
        "Stop-Motion Lego Film",
        "Write, build, shoot, and edit your own short Lego stop-motion film -- "
        "start to finish, your story, released as a real finished film the "
        "family watches together.",
        (
            ("Pick your story",
             "Come up with a short story with a clear beginning, middle, and "
             "end. Keep it small on purpose -- 4 to 6 scenes is plenty for a "
             "first film.\n\n"
             "- Think up 2 or 3 different ideas before picking one -- a "
             "one-line version of each is enough (\"a heist to steal back a "
             "stolen treasure,\" \"two armies fighting over a castle\").\n"
             "- Pick the one that actually excites you most, not the "
             "easiest one to think of.\n"
             "- Say the whole story out loud to a parent, start to finish. "
             "If you get stuck explaining a part, that part isn't figured "
             "out yet -- that's fine, just notice it.\n"
             "- Write down three sentences: how it starts, the big problem "
             "in the middle, how it ends.\n\n"
             "**Before you move on:** can you tell the whole story in under "
             "a minute without stopping to think? If not, sit with it "
             "another day first -- a story you actually know cold makes "
             "every step after this one easier.",
             "paper and pencil (or just talk it through out loud)", "writing", 1, 2),
            ("Write your shot list",
             "Break the story into a numbered list of scenes -- a scene is "
             "anywhere the location or the action changes.\n\n"
             "- For each scene, write down three things: where it happens, "
             "who's in it, what happens.\n"
             "- Number them in order.\n"
             "- Rough sketches are fine -- stick figures and arrows for "
             "movement, it doesn't need to look good.\n\n"
             "**Before you move on:** count your scenes. 4-6 is the sweet "
             "spot for a first film -- more than that and the build-and-"
             "shoot step later gets long. More than 6? Look for two scenes "
             "you could combine into one.",
             "paper, pencil", "writing", 1, 1),
            ("Cast your minifigs",
             "Decide which minifig plays which character. Stop-motion lives "
             "or dies on consistency -- the same figure needs to look the "
             "same in every scene it's in.\n\n"
             "- Pull one minifig for every character in your story before "
             "you do anything else.\n"
             "- Line them up and match each one to a name in your story.\n"
             "- Take a photo of the lineup, or write down which fig is "
             "which character -- you will forget which one was who in a "
             "week.\n\n"
             "**Before you move on:** double-check every character in your "
             "story actually has a fig lined up. A character who doesn't "
             "exist yet in Lego form will trip you up when you get to "
             "building scenes.",
             "your Lego minifigs", "art_and_music", 1, 1),
            ("Build your first set",
             "Build or arrange the set for scene 1 -- for that specific "
             "scene, not just \"a cool set.\"\n\n"
             "- Reread scene 1 on your shot list before you build anything.\n"
             "- Start with what you already have (bricks, baseplates, "
             "existing builds); only reach for cardboard or craft supplies "
             "for what's missing -- a building front, hills, a backdrop "
             "sky.\n"
             "- Build slow, and stop partway through to check it from the "
             "angle the camera will actually see, not just from above.\n"
             "- Leave room for the camera and for hands to reach in and "
             "move minifigs between shots.\n\n"
             "**Before you move on:** stand back and look at the set the "
             "way the camera will see it. Does it look like the place in "
             "your head? Fix it now -- it's much harder to fix once you've "
             "started shooting.",
             "Lego bricks/baseplates, cardboard or foam board, scissors, "
             "tape or glue, paint or felt/cellophane for texture", "art_and_music", 1, 2),
            ("Set up your shooting station",
             "A stop-motion shoot needs two things above all: a camera that "
             "doesn't move, and light that doesn't change.\n\n"
             "- Pick a spot that won't need to move for a few days -- this "
             "isn't a one-sitting job.\n"
             "- Lock the camera down first: a tripod, or a phone wedged "
             "against something solid. Test it by taking two photos in a "
             "row and checking they line up exactly.\n"
             "- Point a desk lamp at the set instead of relying on a "
             "window -- daylight shifts during a shoot and causes flicker.\n"
             "- Install the stop-motion app and find onion-skin mode before "
             "you need it, not in the middle of shooting.\n\n"
             "**Before you move on:** take five test photos in a row "
             "without touching anything else in the room. If they all look "
             "identical, the station is solid. If anything shifted, fix it "
             "now, not mid-scene.",
             "phone or tablet, tripod or something to wedge it steady, a "
             "desk lamp, the Stop Motion Studio app (free)", "occupational_education", 1, 1),
            ("Shoot your first scene",
             "Go slowest on this one, on purpose -- it's brand new, and "
             "mistakes here are cheap to fix. Mistakes later cost more "
             "time.\n\n"
             "- Move one thing a small amount, take a photo, check the "
             "onion-skin, move it a small amount again. Small movements = "
             "smooth motion. Big jumps = jumpy motion.\n"
             "- Don't rush to finish the scene -- a 5-second scene shot "
             "slowly and carefully beats a 15-second scene shot in a "
             "hurry.\n"
             "- Play the shots back after every 10-15 of them to catch "
             "problems early, not after the whole scene is done.\n\n"
             "**Before you move on:** watch the whole scene back. Smooth, "
             "or jumpy in spots? Jumpy usually means the movements were too "
             "big -- worth reshooting that part now rather than living "
             "with it in the finished film.",
             "the set and shooting station from the last two steps", "occupational_education", 1, 2),
            ("Build and shoot the rest of your scenes",
             "Repeat the build-then-shoot loop, one scene at a time, in the "
             "same order as your shot list -- don't jump ahead to a scene "
             "you're more excited about.\n\n"
             "- Each scene: reread it, build or adjust the set, lock the "
             "camera down, shoot slowly, play it back.\n"
             "- It's fine for this to take several separate sessions -- add "
             "one step to this project per remaining scene, so each one "
             "gets its own checkbox instead of feeling like one giant "
             "task.\n\n"
             "**Before you move on to editing:** every scene on your shot "
             "list has its own finished clip. Don't start editing until "
             "they're all shot -- jumping back and forth between shooting "
             "and editing is how scenes get forgotten.",
             "same as the last three steps, one round per scene", "occupational_education", 5, 10),
            ("Add sound and voices",
             "This is the step that turns a silent slideshow into a "
             "movie.\n\n"
             "- Watch each scene silently first and decide what it needs: "
             "voices? footsteps? music? a sound effect?\n"
             "- Record voices in a quiet room, phone close to your mouth -- "
             "redo a line if it's muffled or rushed, don't just keep the "
             "first take.\n"
             "- Try foley before searching for \"real\" sound effects -- "
             "clapping, tapping a table, crinkling paper often sounds "
             "better than a stock sound.\n"
             "- Do one type of sound at a time (all the voices first, then "
             "effects, then music) instead of everything at once.\n\n"
             "**Before you move on:** watch it back with sound. Anything "
             "feel rushed or mumbled? Redo just that one clip -- you don't "
             "have to redo the whole thing.",
             "phone or tablet mic, a quiet room, CapCut or iMovie", "art_and_music", 2, 3),
            ("Edit it all together",
             "This is where all those small separate files finally become "
             "one finished film.\n\n"
             "- Import every scene clip in order first, before trimming "
             "anything -- get the whole film roughly assembled before you "
             "polish any one part.\n"
             "- Watch the rough assembly all the way through once. Notice "
             "what drags or feels rushed.\n"
             "- Trim the slow, boring bits and the too-fast confusing "
             "bits.\n"
             "- Add a simple transition (a cut or fade) between scenes -- "
             "nothing fancy needed for a first film.\n\n"
             "**Before you move on:** watch the full edit start to finish, "
             "no pausing. If a part is confusing on a first watch, a viewer "
             "who's never seen your story will be even more lost there -- "
             "that's the part to go back and fix.",
             "CapCut or iMovie, all your exported scene clips", "occupational_education", 2, 3),
            ("Add titles and credits",
             "Small thing, but it's what makes it feel like a finished "
             "film instead of a school assignment.\n\n"
             "- Title card: just the movie's name, on screen for a couple "
             "seconds at the start.\n"
             "- Credits at the end: \"Directed by\" you, cast (which "
             "minifig played who), any music you used.\n"
             "- Keep it simple -- plain text on a plain background is "
             "completely fine.\n\n"
             "**Before you move on:** read the credits out loud once. Did "
             "you credit everyone who's actually in it?",
             "CapCut or iMovie's title tools", "art_and_music", 1, 1),
            ("Premiere night",
             "The payoff for every step that came before it -- don't rush "
             "this one either.\n\n"
             "- Pick a night, tell the family it's happening ahead of "
             "time, no screens or interruptions during the watch.\n"
             "- Watch it start to finish without pausing to explain or "
             "apologize for anything -- let it just play.\n"
             "- Afterward, ask what people liked best. That's useful "
             "information for the next film, not just a nice moment.",
             "a TV or big screen, snacks", "art_and_music", 1, 1),
        ),
    ),
    (
        "Mini Podcast Series",
        "Plan, record, and release your own mini podcast series -- pick a "
        "subject you actually want to talk about, and turn it into real "
        "episodes people can listen to.",
        (
            ("Pick your show's topic",
             "A podcast is way easier to stick with when the topic is "
             "something you'd talk about anyway, not something you think "
             "you're supposed to make a show about.\n\n"
             "- A few starting points, pick one or mix your own: review "
             "games/movies/shows you actually play or watch, explain a "
             "topic you're genuinely into (space, history, a hobby, a "
             "sport), interview family members about their lives or "
             "opinions, retell a mystery or story episode by episode, an "
             "advice or opinions show, a recap of something happening "
             "now.\n"
             "- Decide: one big topic that carries every episode, or a "
             "different topic each episode?\n"
             "- Say your show's idea out loud in one sentence, the way "
             "you'd describe it to a friend.\n\n"
             "**Before you move on:** could you talk about this topic for "
             "5 minutes right now, off the top of your head, without "
             "running out of things to say? If not, it might be too "
             "narrow -- widen it a little.",
             "paper and pencil (or just talk it through out loud)", "writing", 1, 2),
            ("Decide: audio-only or video",
             "This changes almost everything after this step, so decide "
             "it on purpose instead of drifting into one.\n\n"
             "- **Audio-only:** simpler gear (just a phone or mic), faster "
             "to record and edit, no lighting or camera setup to worry "
             "about, and it's how most real podcasts actually work.\n"
             "- **Video podcast:** lets people see your face and "
             "reactions, works well for things like showing gameplay or "
             "holding up objects on screen, but takes the same "
             "camera-and-lighting setup as the stop-motion film, and "
             "editing takes longer.\n"
             "- If this is your first podcast, audio-only gets you to a "
             "finished episode faster -- you can always add video for a "
             "season two.\n\n"
             "**Before you move on:** write down which one you picked and "
             "why in one sentence. If you can't explain why, default to "
             "audio-only.",
             "none -- this is a decision, not a build", "occupational_education", 1, 1),
            ("Plan your first episode",
             "A podcast episode works better from a loose outline than a "
             "word-for-word script -- scripted episodes usually sound "
             "stiff.\n\n"
             "- Write a simple rundown: how you'll open (who you are, "
             "what the show is), 2-4 main points or segments, how you'll "
             "close.\n"
             "- Do the research before you record, not during: if you're "
             "reviewing something, finish it first and jot down specific "
             "moments and opinions, not vague ones. If you're explaining "
             "a topic, look up 3-5 real facts so what you say is actually "
             "accurate.\n"
             "- Listen to one episode of a real podcast in a similar "
             "style first -- notice how they open the show and how long "
             "they spend per topic.\n\n"
             "**Before you move on:** read your rundown out loud once, "
             "timing it. Way under 3 minutes? You probably need another "
             "talking point. Way over 15? Pick your best points and cut "
             "the rest.",
             "paper and pencil, whatever you're reviewing or researching", "writing", 1, 2),
            ("Set up your recording space",
             "Where you record matters almost as much as what you say -- "
             "a bad room makes even a good episode sound rough.\n\n"
             "- Pick a small, soft room if you can -- a closet with "
             "clothes in it, a bedroom with carpet and curtains. Hard, "
             "empty rooms echo.\n"
             "- Position the phone or mic a few inches from your mouth, "
             "slightly off to the side rather than dead-on, to avoid "
             "popping sounds on words like \"p\" and \"b.\"\n"
             "- Doing video too? Set up the same steady-camera and "
             "lamp-not-window lighting you used for the stop-motion "
             "film.\n"
             "- Record a 10-second test and actually listen back on "
             "headphones before committing to a real take.\n\n"
             "**Before you move on:** play your test clip back. Clear, no "
             "echo or background hum? Fix the room before you record for "
             "real, not after.",
             "phone or a mic, a quiet/soft-surfaced room, headphones for "
             "checking playback", "occupational_education", 1, 1),
            ("Record your first episode",
             "Aim for one solid pass, not a perfect one -- editing fixes "
             "more than you'd think.\n\n"
             "- Follow your rundown loosely -- talk naturally instead of "
             "reading it word for word.\n"
             "- It's fine to pause, mess up, and just redo the last "
             "sentence -- you'll cut the mess-up out later.\n"
             "- Doing video? Keep the camera locked down and the lighting "
             "steady the whole time, same lesson as the film shoot.\n"
             "- Before you stop, play back at least a full minute of what "
             "you recorded to make sure the audio actually came through "
             "and sounds right.\n\n"
             "**Before you move on:** listen to the whole raw recording "
             "once, start to finish. Enough there for a real episode, or "
             "did you run out of things to say partway through? Better to "
             "notice now than after editing.",
             "your recording setup from the last step", "occupational_education", 1, 1),
            ("Edit the episode",
             "Editing is where a rough recording turns into something "
             "people would actually want to listen to.\n\n"
             "- Cut the dead air, the long pauses, and the worst flubbed "
             "lines -- but don't remove every single \"um,\" a few is "
             "normal and cutting them all sounds robotic.\n"
             "- Add a short music clip at the start and end if you want "
             "one -- look for royalty-free/free-to-use music rather than "
             "a random song.\n"
             "- Listen to the whole edit once, headphones on, before "
             "calling it done.\n\n"
             "**Before you move on:** would you want to listen to this if "
             "someone else made it? If a section drags, trim it further -- "
             "much faster to fix now than after you've shared it.",
             "CapCut, iMovie, or a simple audio editor, your raw recording", "occupational_education", 1, 2),
            ("Design your cover art",
             "Every podcast needs a square image that represents the "
             "show -- small step, but it's what makes it feel like a real "
             "show instead of just an audio file.\n\n"
             "- Keep it simple: your show's title, plus one image or icon "
             "that fits the topic.\n"
             "- Make sure the title is readable even as a tiny "
             "thumbnail -- that's how it'll actually show up.\n\n"
             "**Before you move on:** shrink it down on screen until it's "
             "thumbnail-sized. Can you still read the title?",
             "CapCut, Canva, or any simple design app", "art_and_music", 1, 1),
            ("Share your episode",
             "Decide who this is for before you send it anywhere -- same "
             "as any of your recorded projects, this is a choice to make "
             "on purpose.\n\n"
             "- Private and family-only is a completely legitimate "
             "choice, and the simplest one -- a shared folder or a link "
             "works fine.\n"
             "- Want it more widely available someday? That's a bigger "
             "decision (a real podcast platform, a public account) worth "
             "a separate conversation with a parent first, not a "
             "default.\n\n"
             "**Before you move on:** confirm with a parent where this "
             "episode is actually going before you send or post it "
             "anywhere.",
             "wherever you and your family agree the file should live", "occupational_education", 1, 1),
            ("Record your next episodes",
             "Repeat the plan-record-edit loop from the last several "
             "steps, one episode at a time.\n\n"
             "- Each new episode: pick your topic (or the next segment of "
             "an ongoing one), plan a rundown, record, edit, done.\n"
             "- Add one step to this project per additional episode, so "
             "each one gets its own checkbox instead of the whole season "
             "feeling like one giant task.\n"
             "- It gets faster after the first one -- the setup and "
             "rhythm are already figured out.\n\n"
             "**Before you move on to wrapping up the season:** you've "
             "got at least 3 finished episodes. A season of one episode "
             "isn't really a series yet.",
             "same as the recording and editing steps, one round per episode", "occupational_education", 6, 9),
            ("Season listening party",
             "The payoff for a whole season of work.\n\n"
             "- Pick a night and actually play an episode (or your "
             "favorite moments from a few) for the family, out loud, "
             "together.\n"
             "- Let it just play -- no pausing to explain or apologize "
             "for anything.\n"
             "- Afterward, ask what people liked best, and what they'd "
             "want to hear more of in season two.",
             "a speaker, snacks", "art_and_music", 1, 1),
        ),
    ),
    (
        "Toy Photography",
        "Learn real photography technique and use it to shoot a themed "
        "photo series starring your own toys -- your subject, your "
        "style, turned into a finished collection you're proud to show "
        "off.",
        (
            ("Pick your toy and your theme",
             "Pick which toy or toys are starring in this -- Legos, "
             "action figures, dinosaurs, cars, whatever you actually want "
             "to shoot -- and a theme that gives the whole series a point "
             "instead of just random snapshots.\n\n"
             "- A few theme starting points: an adventure told across "
             "several photos, \"a day in the life of\" your toy, a \"tiny "
             "world\" series shot in different real locations around your "
             "house or yard, dramatic action or battle shots.\n"
             "- Pick a theme you can actually finish in 5-8 photos -- not "
             "an epic.\n\n"
             "**Before you move on:** can you describe your theme in one "
             "sentence? If it takes three sentences to explain, it's "
             "probably still two ideas -- pick one.",
             "the toy(s) you're shooting", "art_and_music", 1, 1),
            ("Learn the core techniques before you shoot",
             "This is the step that actually teaches you photography, "
             "not just \"take some pictures\" -- try each of these on "
             "purpose before your real shoot.\n\n"
             "- **Rule of thirds:** turn on your camera's grid lines. "
             "Instead of putting your toy dead center, line it up on one "
             "of the grid lines or where two lines cross -- it almost "
             "always looks more interesting.\n"
             "- **Get to eye level:** get down low, level with the toy, "
             "instead of shooting down from standing height. This is the "
             "single biggest thing that makes a toy photo look like a "
             "real scene instead of \"a toy on a table.\"\n"
             "- **Light:** soft, indirect light (near a window, an "
             "overcast day) looks better than harsh direct sun. Walk "
             "around your toy and watch how the shadows change before "
             "you pick your angle.\n"
             "- **Depth:** get close to your subject and let the "
             "background go soft/blurry if your camera does that (often "
             "called portrait mode) -- it makes the toy feel bigger and "
             "more real.\n"
             "- **Forced perspective:** put the toy close to the camera "
             "with something real far in the background (a tree, a "
             "hill) -- it can make a small toy look full-sized.\n"
             "- Actually go take 5 test shots right now, one technique at "
             "a time, and compare them.\n\n"
             "**Before you move on:** look at your 5 test shots. Which "
             "technique made the biggest difference? Keep that one in "
             "mind for your real shoot.",
             "your phone or camera, a few household objects to test with", "art_and_music", 1, 2),
            ("Scout your locations",
             "Find the real-world spots you'll actually shoot in before "
             "the day you shoot.\n\n"
             "- Walk around inside and outside and find 3-5 spots that "
             "fit your theme.\n"
             "- Check the light at each spot -- morning and afternoon "
             "light look very different in the same location.\n"
             "- Look for spots with an interesting background that isn't "
             "cluttered or messy right behind your toy.\n\n"
             "**Before you move on:** for each spot, can you say in one "
             "sentence what shot you'd get there? No answer for a spot? "
             "Drop it from the list.",
             "none -- just your eyes and your house/yard", "art_and_music", 1, 1),
            ("Plan your shot list",
             "Same idea as a shot list for a film -- a short plan so "
             "you're not standing there blank when you get to a "
             "location.\n\n"
             "- For each planned photo, jot down: which toy, which "
             "location, what's happening in the shot, which technique "
             "from the last step you're using.\n"
             "- Doesn't need to be long -- one line per shot is plenty.\n\n"
             "**Before you move on:** count your planned shots. 8-12 is a "
             "good range for a first collection -- covers a real series "
             "without dragging on forever.",
             "paper and pencil", "writing", 1, 1),
            ("Shoot your first batch",
             "Go slower than feels necessary on this one -- the goal "
             "isn't to burn through your shot list fast, it's to "
             "actually get good shots.\n\n"
             "- For each shot, take at least 3 variations -- a different "
             "angle, a different distance, a different bit of framing -- "
             "instead of one photo and moving on. Professionals call this "
             "\"covering\" a shot.\n"
             "- Check your screen after each setup, not just at the end -- "
             "catch a blurry or badly lit shot while the toy is still "
             "right there, not after you've packed up.\n"
             "- Use the eye-level and rule-of-thirds habits from step 2 "
             "on every single shot, on purpose, until they stop feeling "
             "like extra effort.\n\n"
             "**Before you move on:** for your first location, do you "
             "have at least one shot you're genuinely happy with? If not, "
             "it's worth going back before moving to the next spot.",
             "your shot list, the toy(s), your camera", "occupational_education", 1, 2),
            ("Review and cull your shots",
             "A real photography skill: being willing to ignore most of "
             "what you shot and keep only the best.\n\n"
             "- Go through everything from this location and pick your "
             "actual favorites -- expect to keep maybe 1 in 5.\n"
             "- For each favorite, say out loud (or write down) why it's "
             "the best version of that shot -- that's what teaches you to "
             "notice technique actually working.\n"
             "- Delete or archive the rest so they're not cluttering your "
             "search for favorites later.\n\n"
             "**Before you move on:** do your favorites actually use what "
             "you learned about thirds, eye level, light, and depth, or "
             "did you just pick the ones where the toy looks clearest? "
             "Both matter, but technique is the point of this project.",
             "your shots from this location", "art_and_music", 1, 1),
            ("Shoot your remaining locations",
             "Repeat the shoot-and-cull loop (the last two steps) once "
             "for each remaining spot on your list.\n\n"
             "- Same routine each time: reread your plan for that spot, "
             "check the light, shoot multiple variations, review and "
             "cull before moving on.\n"
             "- Add one step to this project per remaining location, so "
             "each one gets its own checkbox.\n\n"
             "**Before you move on to editing:** every location on your "
             "shot list has at least one favorite shot picked out.",
             "same as the last two steps, one round per location", "occupational_education", 3, 6),
            ("Edit your favorites",
             "Light editing only -- the goal is polishing a shot that "
             "already works, not rescuing one that doesn't.\n\n"
             "- Crop to improve the composition if needed.\n"
             "- Adjust brightness or straighten a tilted horizon.\n"
             "- Free apps like Snapseed work fine -- avoid heavy filters "
             "that hide the actual photo.\n\n"
             "**Before you move on:** compare the edited version to the "
             "original. Better version of the same photo, or does it "
             "look fake or overdone? If it's the second one, pull back.",
             "Snapseed or your phone's built-in editor, your favorite shots", "occupational_education", 1, 2),
            ("Put together your collection",
             "Turn your best shots into one finished thing, not just a "
             "folder of images.\n\n"
             "- Options: a printed photo book or scrapbook, a shared "
             "digital album, or a slideshow with captions.\n"
             "- Write a short caption for each photo -- what it is, or "
             "the little story it's telling.\n"
             "- Put them in an order that makes sense for your theme, not "
             "just the order you shot them.\n\n"
             "**Before you move on:** look at the whole collection in "
             "order, start to finish. One series, or a random pile of toy "
             "photos? If it's the second one, the captions and the order "
             "are what tie it together -- work on those.",
             "a scrapbook/photo album, or a digital album/slideshow tool, "
             "printing if you want physical copies", "art_and_music", 1, 2),
            ("Gallery night",
             "Show off the finished collection -- this is the payoff for "
             "all the shooting and culling.\n\n"
             "- Pick a night and actually show it to the family -- a "
             "slideshow, prints laid out on a table, or a shared album, "
             "whichever you made.\n"
             "- Let people look through it without narrating over every "
             "single photo -- let the captions do that work.\n"
             "- Ask which shots people liked best -- that's real feedback "
             "for next time.",
             "however you built your collection", "art_and_music", 1, 1),
        ),
    ),
)

# Leitner intervals in days, indexed by box number (1-5).
LEITNER_INTERVALS = {1: 1, 2: 3, 3: 7, 4: 16, 5: 35}


def connect(db_path: str | Path | None = None) -> sqlite3.Connection:
    path = Path(db_path or config.DEFAULT_DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _rows(cursor: sqlite3.Cursor) -> list[dict[str, Any]]:
    return [dict(row) for row in cursor.fetchall()]


def _row(cursor: sqlite3.Cursor) -> dict[str, Any] | None:
    row = cursor.fetchone()
    return dict(row) if row else None


class Database:
    """One connection, one repository of typed-ish methods per domain.

    Already broken into `# -- section --` banners below, in this order --
    grep this file for `^    # --` to jump straight between them: schema
    (migrations/backfills), settings, students, interests, math mastery,
    topic web (spiderweb strategies), books, vocabulary (Leitner spaced
    repetition), lessons (incl. quizzes/writing responses/assessments),
    activities and multi-subject credits, Tier 3 choice topics, Landon's
    Travels, Check-In (daily feelings journal), Big Projects, Core life
    skills, Declaration of Intent, district documents, morning routine,
    vocabulary review log, Friday plan items, courses, school-year helper.
    """

    def __init__(self, db_path: str | Path | None = None):
        self.path = Path(db_path or config.DEFAULT_DB_PATH)
        self.conn = connect(self.path)
        # `ui.get_db()` caches one Database (and so one Connection) per
        # server process with `st.cache_resource` -- every browser session,
        # parent's or his, shares it. That's fine for a plain INSERT/UPDATE
        # statement, but a handful of methods below read a lesson's
        # `metadata` blob, mutate the dict in Python, and write the whole
        # thing back -- two of those interleaving (a parent bouncing one
        # activity while he saves another, at the same moment) can silently
        # drop whichever wrote first. Every such method takes this lock for
        # its entire read-modify-write span, which is enough to close that
        # window completely: one process, one connection, so one lock is
        # authoritative over all of it. (Reentrant rather than a plain Lock
        # only as cheap insurance against a future method calling another
        # locked one -- none currently do.)
        self._lock = threading.RLock()
        self.migrate()

    # -- schema ---------------------------------------------------------------

    def migrate(self) -> None:
        self.conn.executescript(SCHEMA_PATH.read_text())
        # Runs first, right after executescript (which commits any pending
        # transaction before it runs) and before any other migration below
        # issues DML of its own -- it needs to toggle the foreign_keys
        # pragma, which SQLite silently no-ops in the middle of a
        # transaction, so nothing else can be allowed to open one first.
        self._migrate_activities_allow_projects_tier()
        # `CREATE TABLE IF NOT EXISTS` above only covers a table's first-ever
        # creation -- a family's existing life_skills table predates the
        # `materials`/`active` columns, so they need adding here instead.
        self._ensure_column("life_skills", "materials", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column("life_skills", "active", "INTEGER NOT NULL DEFAULT 1")
        self._ensure_column("life_skills", "scheduled_for", "TEXT")
        # A submit -> approve gate on life skills, the same one lessons, travel
        # entries and project steps carry: 'assigned' (his to do), 'submitted'
        # (he marked it done, waiting on a parent), 'needs_revision' (a parent
        # sent it back with `feedback`), 'approved' (a parent signed off --
        # `completed_on` is set and the occ-ed hours are logged). Reported: a
        # skill he ticked "done" by accident counted and logged hours with no
        # way for a parent to undo it, and nothing asked a parent first.
        # `completed_on` stays the single "earned" signal everything else reads
        # (XP, Compliance, badges), set only on approval; `logged_activity_id`
        # remembers the hours row that approval created so an undo can remove
        # exactly it. An existing done skill (from before this gate) is
        # normalized to 'approved' just below so it doesn't reappear as unstarted.
        # A daily reading target on a book (0 = none, the old behaviour: just
        # track the page). Column-added here so an existing family's books gain
        # it without a rebuild; the reading_log table itself is covered by the
        # CREATE TABLE IF NOT EXISTS in schema.sql, which runs on every open.
        self._ensure_column("books", "pages_per_day", "INTEGER NOT NULL DEFAULT 0")
        self._ensure_column("books", "reading_days", "TEXT NOT NULL DEFAULT ''")
        # A message can optionally reference a lesson (and an activity in it) --
        # added here for a DB whose `messages` table was created before these.
        # Plain INTEGER on the ALTER path (the FK lives in schema.sql for fresh
        # tables); a dangling lesson_id is handled defensively where it's read.
        self._ensure_column("messages", "lesson_id", "INTEGER")
        self._ensure_column("messages", "activity_index", "INTEGER")
        self._ensure_column("life_skills", "status", "TEXT NOT NULL DEFAULT 'assigned'")
        self._ensure_column("life_skills", "feedback", "TEXT")
        self._ensure_column("life_skills", "logged_activity_id", "INTEGER")
        self.conn.execute(
            "UPDATE life_skills SET status = 'approved' "
            "WHERE completed_on IS NOT NULL AND completed_on != '' AND status = 'assigned'"
        )
        self._ensure_column("project_steps", "min_days", "INTEGER NOT NULL DEFAULT 1")
        self._ensure_column("project_steps", "max_days", "INTEGER NOT NULL DEFAULT 1")
        self._ensure_column("big_projects", "shelved", "INTEGER NOT NULL DEFAULT 0")
        # Default 1 here is purely for every step that already existed before
        # this column did -- they stay exactly as visible as they always
        # were. A brand new step gets its `active` value explicitly, from
        # add_project_step's own default (see there for why that one's 0).
        self._ensure_column("project_steps", "active", "INTEGER NOT NULL DEFAULT 1")
        self._ensure_column("project_steps", "scheduled_for", "TEXT")
        # A submit -> review -> approve gate on project steps, the same one
        # lessons and travel entries carry: 'planned' (his to do), 'submitted'
        # (waiting on a parent), 'needs_revision' (sent back), 'completed'
        # (approved). Default 'planned'; a step that already had a completed_on
        # from before this column is normalized to 'completed' just below so an
        # old finished step doesn't reappear as unstarted.
        self._ensure_column("project_steps", "status", "TEXT NOT NULL DEFAULT 'planned'")
        self._ensure_column("project_steps", "submission", "TEXT")
        self._ensure_column("project_steps", "feedback", "TEXT")
        self.conn.execute(
            "UPDATE project_steps SET status = 'completed' "
            "WHERE completed_on IS NOT NULL AND status = 'planned'"
        )
        self._ensure_column("activities", "course_id", "INTEGER REFERENCES courses(id) ON DELETE SET NULL")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_activities_course ON activities (course_id)")
        # Default 1 for the same reason project_steps' own migration is: a
        # topic that already existed before this column did stays exactly
        # as visible as it always was.
        self._ensure_column("choice_topics", "active", "INTEGER NOT NULL DEFAULT 1")
        self._ensure_column("choice_topics", "scheduled_for", "TEXT")
        # No CHECK here (same reasoning travel_entries.status' own migration
        # gives, a few lines up) -- SQLite enum validation for an
        # ALTER-added column is enforced in Python instead, at
        # ensure_travel_log_project. Every project that already existed
        # before this column did is 'steps', which is exactly what it
        # already was.
        self._ensure_column("big_projects", "kind", "TEXT NOT NULL DEFAULT 'steps'")
        # Same reasoning as `kind` just above -- no CHECK on the ALTER-added
        # column, enum validation enforced in Python instead (add_big_project
        # raises on an unrecognized mode). Every project that already existed
        # before this column did was an ordinary fixed-order project, which
        # is exactly what 'linear' already means.
        self._ensure_column("big_projects", "mode", "TEXT NOT NULL DEFAULT 'linear'")
        self._migrate_big_projects_drop_kind_check()
        self._ensure_column(
            "project_steps", "parent_step_id", "INTEGER REFERENCES project_steps(id) ON DELETE CASCADE"
        )
        # Runs before the migration below, not after: that migration inserts
        # travel_entries rows (from the old park_visits table) through
        # add_travel_entry, which writes every one of these columns -- if
        # they didn't exist yet, that INSERT would fail outright, the exact
        # opposite ordering hazard from the books rebuild further down.
        self._ensure_column("travel_entries", "favorite_moment", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column("travel_entries", "would_return", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column("travel_entries", "status", "TEXT NOT NULL DEFAULT 'completed'")
        self._ensure_column("travel_entries", "scheduled_for", "TEXT")
        self._ensure_column("travel_entries", "revision_note", "TEXT NOT NULL DEFAULT ''")
        # A parent-set checklist (one requirement per line) shown to the student
        # while he writes the entry up -- see TRAVEL_JOURNAL_DEFAULT_REQUIREMENTS.
        self._ensure_column("travel_entries", "requirements", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column("travel_entries", "parent_feedback", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column("travel_entries", "feedback_read_at", "TEXT")
        self._ensure_column("travel_entries", "feedback_reply", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column("travel_entries", "active", "INTEGER NOT NULL DEFAULT 1")
        # The business job now credits Math (bookkeeping) and Writing (flyers,
        # receipts) as their own small blocks, each linked so a deleted job takes
        # them with it. Added via ALTER (no CHECK) for databases whose
        # business_jobs predates these columns.
        self._ensure_column("business_jobs", "math_activity_id", "INTEGER")
        self._ensure_column("business_jobs", "writing_activity_id", "INTEGER")
        # Issuing a course's credit when it's complete (transcript-ready) --
        # added for databases whose courses table predates these columns.
        self._ensure_column("courses", "credit_awarded", "INTEGER NOT NULL DEFAULT 0")
        self._ensure_column("courses", "completed_on", "TEXT NOT NULL DEFAULT ''")
        # Spelling: keep exactly what he typed per word, and how long each
        # daily/quiz submission took, so a parent can see his real submission and
        # pacing -- not just a right/wrong tally.
        self._ensure_column("spelling_attempts", "typed", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column("spelling_attempts", "duration_seconds", "INTEGER")
        self._ensure_column("spelling_quiz_results", "duration_seconds", "INTEGER")
        # Spelling "study step": each word can carry how to learn it -- a meaning,
        # a syllable breakdown, its word-parts (root/prefix/suffix), and a memory
        # trick. Optional (older rows and a thin generation just leave them blank).
        self._ensure_column("spelling_words", "definition", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column("spelling_words", "syllables", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column("spelling_words", "word_parts", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column("spelling_words", "memory_trick", "TEXT NOT NULL DEFAULT ''")
        # A house number on his neighborhood map -- the real identifier for a
        # customer's house (his private tracker, never the public flyer).
        self._ensure_column("business_houses", "number", "TEXT NOT NULL DEFAULT ''")
        self._backfill_life_skill_content()
        self._backfill_life_skill_catalog()
        self._backfill_life_skill_credits()
        self._backfill_coding_module_catalog()
        self._migrate_park_visits_to_travel_entries()
        self._migrate_interests_string_to_list()
        self._migrate_journal_entries_allow_multiple_per_day()
        self._migrate_books_allow_upcoming_status()
        self._migrate_lessons_allow_review_states()
        self._migrate_activities_allow_coding_tier()
        self._migrate_autocredit_existing_courses()
        self._backfill_completed_lesson_done_signal()
        # Runs after the rebuild above, not before: that rebuild recreates
        # `books` from its own hardcoded column list on a database old enough
        # to need it, which would otherwise silently drop a column added here
        # first, same failure shape _migrate_activities_allow_projects_tier's
        # own comment warns about.
        self._ensure_column("books", "ai_summary", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column("quiz_attempts", "duration_seconds", "INTEGER")
        # A parent-editable time estimate per board story (sprint-points style,
        # reported directly: "just like point scorng in sprints"). NULL means
        # "no override -- use the rough default" (ui.board_item_minutes), so
        # every existing row keeps behaving exactly as it did before the column
        # existed. One nullable column on each of the six board story types.
        for _est_table in (
            "lessons", "life_skills", "coding_modules",
            "choice_topics", "project_steps", "travel_entries",
        ):
            self._ensure_column(_est_table, "estimate_minutes", "INTEGER")
        self._backfill_big_project_step_content()
        self._backfill_big_project_catalog()
        # Credit hours for work finished before Big Projects / coding logged any
        # -- same one-time, idempotent top-up `_backfill_life_skill_credits` does
        # for life skills. Runs after the catalog/content backfills so every
        # completed row is present first.
        self._backfill_project_step_credits()
        self._backfill_coding_credits()
        self._backfill_quiz_credits()
        self._backfill_declaration_url_default()
        for key, value in config.DEFAULT_SETTINGS.items():
            self.conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (key, value)
            )
        self.conn.commit()
        self._reconcile_stale_math_mastery()
        self._migrate_grade_weights_two_surface()
        self._migrate_math_drop_mastery_slice()
        self._migrate_khan_checkpoint_icon()
        self._migrate_khan_unit_numbers()
        self._prune_retired_seed_rewards()

    def _migrate_khan_checkpoint_icon(self) -> None:
        """One-time: Khan checkpoint (quiz / unit test) cards created before the
        icon change baked a ✅ into their stored title/payload, which read as a
        completion check. Rewrite those to 📝. Idempotent -- only rows still
        holding a ✅ are touched, so it's a no-op once clean."""
        self.conn.execute(
            "UPDATE lessons SET title = REPLACE(title, '✅', '📝') "
            "WHERE agent = 'khan' "
            "AND json_extract(metadata, '$.khan_checkpoint') = 1 "
            "AND title LIKE '%✅%'"
        )
        self.conn.execute(
            "UPDATE lessons SET payload = REPLACE(payload, '✅', '📝') "
            "WHERE agent = 'khan' "
            "AND json_extract(metadata, '$.khan_checkpoint') = 1 "
            "AND payload LIKE '%✅%'"
        )
        self.conn.commit()

    def _migrate_khan_unit_numbers(self) -> None:
        """One-time: freeze a stable ``khan_unit_number`` on every Khan card that
        lacks one, by the course's own load order (the earliest card id in each
        unit). Without a stored number the tracker/backlog numbered units by their
        position among the ones still showing, so finishing Unit 1 made Unit 2
        renumber to 1 -- reported directly. Freezing the number stops that; a parent
        can still set a unit's number by hand. Idempotent: units that already carry
        a number (or have no missing cards) are left untouched."""
        rows = _rows(self.conn.execute(
            "SELECT id, subject, metadata FROM lessons WHERE agent = 'khan' ORDER BY id"
        ))
        # course group -> {course_id -> {min_id, has_number, missing:[card ids]}}
        groups: dict[str, dict[str, dict[str, Any]]] = {}
        for row in rows:
            try:
                meta = json.loads(row["metadata"] or "{}")
            except (ValueError, TypeError):
                continue
            cid = meta.get("khan_course_id")
            if not cid:
                continue
            group_key = meta.get("khan_course_name") or f"subject:{row['subject']}"
            unit = groups.setdefault(group_key, {}).setdefault(
                cid, {"min_id": row["id"], "has_number": False, "missing": []}
            )
            unit["min_id"] = min(unit["min_id"], row["id"])
            if meta.get("khan_unit_number"):
                unit["has_number"] = True
            else:
                unit["missing"].append(row["id"])
        changed = False
        for units in groups.values():
            ordered = sorted(units.items(), key=lambda kv: kv[1]["min_id"])
            for index, (_cid, unit) in enumerate(ordered, start=1):
                if unit["has_number"] or not unit["missing"]:
                    continue
                for card_id in unit["missing"]:
                    self.conn.execute(
                        "UPDATE lessons SET metadata = "
                        "json_set(metadata, '$.khan_unit_number', ?) WHERE id = ?",
                        (index, card_id),
                    )
                changed = True
        if changed:
            self.conn.commit()

    def _migrate_grade_weights_two_surface(self) -> None:
        """One-time, flag-guarded: collapse any stored four-lane grade weights
        into the two-surface model. Reading folds into the quiz, writing folds
        into the hand-in (assessment) -- so `reading:15` is added to `quizzes`
        and `writing:40` is added to `assessment`, preserving each subject's
        emphasis. Only touches settings that still carry a `writing` or
        `reading` weight; a parent who has already customized to the new keys is
        left alone. Fresh databases seed the new defaults directly and this is a
        no-op for them."""
        if self.get_setting("_grade_weights_two_surface_v1"):
            return
        for agent in ("math", "english", "science", "history"):
            raw = self.get_setting(f"grade_weights_{agent}")
            if not raw or ("writing" not in raw and "reading" not in raw):
                continue
            merged: dict[str, int] = {}
            for chunk in raw.split(","):
                key, _, value = chunk.partition(":")
                key = key.strip()
                try:
                    n = int(value.strip())
                except ValueError:
                    continue
                # reading -> quizzes, writing -> assessment; others keep their key.
                target = {"reading": "quizzes", "writing": "assessment"}.get(key, key)
                merged[target] = merged.get(target, 0) + n
            if merged:
                remapped = ",".join(f"{k}:{v}" for k, v in merged.items())
                self.set_setting(f"grade_weights_{agent}", remapped)
        self.conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) "
            "VALUES ('_grade_weights_two_surface_v1', '1')"
        )
        self.conn.commit()

    def _migrate_math_drop_mastery_slice(self) -> None:
        """One-time, flag-guarded: fold math's `mastery` weight into `quizzes`.

        The mastery slice graded only Compass's own math skill graph; for a
        family driving Khan it never moved, freezing ~a third of the math grade
        in place (reported: "landons math grade is stuck ... we are really
        driving khan"). Khan quiz/test scores live in the `quizzes` lane, so
        moving the weight there lets them drive the math grade. Folds the slice
        rather than dropping it, so the subject's total stays 100. A parent who
        has already removed mastery (no `mastery` key) is left untouched."""
        if self.get_setting("_math_drop_mastery_v1"):
            return
        raw = self.get_setting("grade_weights_math")
        if raw and "mastery" in raw:
            merged: dict[str, int] = {}
            for chunk in raw.split(","):
                key, _, value = chunk.partition(":")
                key = key.strip()
                try:
                    n = int(value.strip())
                except ValueError:
                    continue
                target = "quizzes" if key == "mastery" else key
                merged[target] = merged.get(target, 0) + n
            if merged:
                self.set_setting(
                    "grade_weights_math",
                    ",".join(f"{k}:{v}" for k, v in merged.items()),
                )
        self.conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) "
            "VALUES ('_math_drop_mastery_v1', '1')"
        )
        self.conn.commit()

    def _reconcile_stale_math_mastery(self) -> None:
        """One-time cleanup, guarded by a flag: now that recording a quiz keeps
        mastery honest going forward (`_reconcile_math_mastery`), bring the
        already-stored masteries into line once. A skill marked 'mastered' whose
        most recent quiz -- on any lesson carrying its skill_id -- is below the
        pass bar is dropped to in_progress. This is what clears a stale
        'mastered at 80%' minted before the rule existed. It runs exactly once;
        afterward only a NEW below-pass quiz can un-master a skill, so a parent's
        later deliberate override (or a genuine re-mastery) is never clobbered."""
        if self.get_setting("_mastery_reconciled_v1"):
            return
        pass_bar = self.get_int_setting("quiz_pass_percent")
        mastered = self.conn.execute(
            "SELECT student_id, skill_id FROM skill_mastery WHERE status = 'mastered'"
        ).fetchall()
        for row in mastered:
            att = self.conn.execute(
                "SELECT qa.correct AS c, qa.total AS t FROM quiz_attempts qa "
                "JOIN lessons l ON l.id = qa.lesson_id "
                "WHERE qa.student_id = ? "
                "AND json_extract(l.metadata, '$.skill_id') = ? AND qa.total > 0 "
                "ORDER BY qa.attempted_on DESC, qa.id DESC LIMIT 1",
                (row["student_id"], row["skill_id"]),
            ).fetchone()
            if att and 100 * att["c"] / att["t"] < pass_bar:
                pct = round(100 * att["c"] / att["t"])
                self.set_mastery(
                    row["student_id"], row["skill_id"], "in_progress", score=pct,
                    notes=f"Dropped from mastered — latest quiz {pct}%.",
                )
        self.conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('_mastery_reconciled_v1', '1')"
        )
        self.conn.commit()

    def _prune_retired_seed_rewards(self) -> None:
        """One-time, flag-guarded: drop retired seed rewards
        (config.XP_RETIRED_SEED_REWARDS) from a parent's saved reward library.
        Needed because add_reward_to_library persists the merged seed+saved list,
        so a seed reward can get baked into the saved setting -- and then removing
        it from the config seed alone wouldn't clear it from an existing DB. Runs
        once; a parent who later deliberately re-adds one of these by hand is left
        alone. No-op on a fresh DB (nothing saved yet)."""
        if self.get_setting("_pruned_retired_seed_rewards_v1"):
            return
        retired = {n.strip().lower() for n in config.XP_RETIRED_SEED_REWARDS}
        raw = self.get_setting("xp_reward_library")  # xp._REWARD_LIBRARY_SETTING
        if raw and retired:
            try:
                parsed = json.loads(raw)
            except (ValueError, TypeError):
                parsed = None
            if isinstance(parsed, list):
                kept = [
                    row for row in parsed
                    if not (
                        isinstance(row, dict)
                        and str(row.get("name", "")).strip().lower() in retired
                    )
                ]
                if len(kept) != len(parsed):
                    self.set_setting("xp_reward_library", json.dumps(kept))
        self.conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) "
            "VALUES ('_pruned_retired_seed_rewards_v1', '1')"
        )
        self.conn.commit()

    def _ensure_column(self, table: str, column: str, ddl: str) -> None:
        existing = {row["name"] for row in self.conn.execute(f"PRAGMA table_info({table})")}
        if column not in existing:
            self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")

    def _backfill_declaration_url_default(self) -> None:
        """`declaration_url` predates knowing the family's actual district --
        it was seeded blank on purpose rather than guessed. Now that their
        real district packet has told us, upgrade it, but only if it's still
        sitting at that original blank default -- a parent who already typed
        their own value in keeps it untouched. `declaration_mail_to` needs no
        equivalent: it's a brand-new setting key, so the normal INSERT OR
        IGNORE seeding below already covers it for every database, new or
        existing."""
        row = self.conn.execute(
            "SELECT value FROM settings WHERE key = 'declaration_url'"
        ).fetchone()
        if row is not None and row["value"] == "":
            self.conn.execute(
                "UPDATE settings SET value = ? WHERE key = 'declaration_url'",
                (config.DEFAULT_SETTINGS["declaration_url"],),
            )

    def _migrate_activities_allow_projects_tier(self) -> None:
        """activities.tier had a CHECK constraint listing the tiers that
        predates Big Projects and Morning Routine -- SQLite can't ALTER a
        CHECK constraint in place, so this rebuilds the table with
        'projects'/'wellness' added, keeping every row (same id, so
        activity_subject_credits' foreign keys still point at the right
        one).

        Built new-name-first rather than rename-old-then-recreate: SQLite's
        ALTER TABLE RENAME rewrites *other* tables' foreign key clauses to
        follow the renamed table, so renaming `activities` away would leave
        activity_subject_credits permanently pointing at `activities_old`
        even after that table is long gone. Building `activities_new` and
        renaming it into the vacated `activities` name never touches
        anything that references `activities` by its real name, so that
        foreign key is never disturbed."""
        table = _row(
            self.conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='activities'"
            )
        )
        if table is None or "'wellness'" in (table["sql"] or ""):
            return  # no table yet, or already rebuilt with the new tiers
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.conn.execute(
            "CREATE TABLE activities_new ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,"
            "lesson_id INTEGER REFERENCES lessons(id) ON DELETE SET NULL,"
            "title TEXT NOT NULL,"
            "description TEXT NOT NULL DEFAULT '',"
            "tier TEXT NOT NULL CHECK (tier IN "
            "('core', 'folded', 'choice', 'life_skills', 'projects', 'wellness')),"
            "primary_subject TEXT NOT NULL,"
            "source TEXT NOT NULL DEFAULT 'manual',"
            "minutes INTEGER NOT NULL CHECK (minutes > 0),"
            "occurred_on TEXT NOT NULL,"
            "location TEXT NOT NULL DEFAULT '',"
            "created_at TEXT NOT NULL DEFAULT (datetime('now'))"
            ")"
        )
        self.conn.execute(
            "INSERT INTO activities_new "
            "(id, student_id, lesson_id, title, description, tier, primary_subject, "
            " source, minutes, occurred_on, location, created_at) "
            "SELECT id, student_id, lesson_id, title, description, tier, primary_subject, "
            "source, minutes, occurred_on, location, created_at FROM activities"
        )
        self.conn.execute("DROP TABLE activities")
        self.conn.execute("ALTER TABLE activities_new RENAME TO activities")
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_activities_student_date "
            "ON activities (student_id, occurred_on)"
        )
        self.conn.commit()
        self.conn.execute("PRAGMA foreign_keys = ON")

    def _migrate_activities_allow_coding_tier(self) -> None:
        """Same shape as `_migrate_activities_allow_projects_tier` -- SQLite
        still can't ALTER a CHECK constraint in place, so this rebuilds
        `activities` again with 'coding' added to the tier list, keeping
        every row (same id, so activity_subject_credits' foreign keys still
        point at the right one).

        Runs after `course_id` is guaranteed to exist (see the
        `_ensure_column` call for it, up above): unlike the *original*
        rebuild -- which predates `course_id` entirely and so never had to
        carry it -- this one's own `activities_new` table declares it from
        the start and copies it across, so a family's existing course tags
        survive this rebuild instead of getting silently dropped and then
        recreated blank."""
        table = _row(
            self.conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='activities'"
            )
        )
        if table is None or "'coding'" in (table["sql"] or ""):
            return  # no table yet, or already rebuilt with the new tier
        self.conn.commit()
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.conn.execute(
            "CREATE TABLE activities_new ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,"
            "lesson_id INTEGER REFERENCES lessons(id) ON DELETE SET NULL,"
            "course_id INTEGER REFERENCES courses(id) ON DELETE SET NULL,"
            "title TEXT NOT NULL,"
            "description TEXT NOT NULL DEFAULT '',"
            "tier TEXT NOT NULL CHECK (tier IN "
            "('core', 'folded', 'choice', 'life_skills', 'projects', 'wellness', 'coding')),"
            "primary_subject TEXT NOT NULL,"
            "source TEXT NOT NULL DEFAULT 'manual',"
            "minutes INTEGER NOT NULL CHECK (minutes > 0),"
            "occurred_on TEXT NOT NULL,"
            "location TEXT NOT NULL DEFAULT '',"
            "created_at TEXT NOT NULL DEFAULT (datetime('now'))"
            ")"
        )
        self.conn.execute(
            "INSERT INTO activities_new "
            "(id, student_id, lesson_id, course_id, title, description, tier, "
            " primary_subject, source, minutes, occurred_on, location, created_at) "
            "SELECT id, student_id, lesson_id, course_id, title, description, tier, "
            "primary_subject, source, minutes, occurred_on, location, created_at FROM activities"
        )
        self.conn.execute("DROP TABLE activities")
        self.conn.execute("ALTER TABLE activities_new RENAME TO activities")
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_activities_student_date "
            "ON activities (student_id, occurred_on)"
        )
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_activities_course ON activities (course_id)"
        )
        self.conn.commit()
        self.conn.execute("PRAGMA foreign_keys = ON")

    def _migrate_big_projects_drop_kind_check(self) -> None:
        """A database created fresh from an older schema.sql baked a
        `CHECK (kind IN ('steps', 'travel_log'))` into `big_projects`, so
        inserting the newer 'business' kind (Database.ensure_business_project)
        fails outright. SQLite still can't ALTER a CHECK in place, so rebuild the
        table without the kind CHECK -- matching the choice already made for
        already-migrated databases, where `kind` was added via ALTER with no
        CHECK at all (see migrate()) and validation lives in Python.

        No-op unless that exact restrictive CHECK is present: a database that got
        `kind` via the ALTER path (no CHECK) and one already rebuilt here both
        skip, so this only ever runs once, on the databases that need it.

        Same new-name-first, rename-into-the-vacated-name shape as the
        `activities` rebuilds above, for the same reason: `project_steps`
        references `big_projects` by that name (ON DELETE CASCADE), so building
        `big_projects_new` and renaming it into the freed `big_projects` name
        never disturbs that foreign key. Foreign keys are off across the swap so
        dropping the old table can't cascade-delete the student's project steps;
        the rows are preserved with their ids, so those references still line up."""
        table = _row(
            self.conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='big_projects'"
            )
        )
        if table is None or "kind IN ('steps', 'travel_log')" not in (table["sql"] or ""):
            return  # no table yet, got kind via ALTER (no CHECK), or already rebuilt
        self.conn.commit()
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.conn.execute(
            "CREATE TABLE big_projects_new ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,"
            "title TEXT NOT NULL,"
            "vision TEXT NOT NULL DEFAULT '',"
            "sort_order INTEGER NOT NULL DEFAULT 0,"
            "shelved INTEGER NOT NULL DEFAULT 0,"
            "kind TEXT NOT NULL DEFAULT 'steps',"
            "mode TEXT NOT NULL DEFAULT 'linear' CHECK (mode IN ('linear', 'choice')),"
            "created_at TEXT NOT NULL DEFAULT (datetime('now'))"
            ")"
        )
        self.conn.execute(
            "INSERT INTO big_projects_new "
            "(id, student_id, title, vision, sort_order, shelved, kind, mode, created_at) "
            "SELECT id, student_id, title, vision, sort_order, shelved, kind, mode, created_at "
            "FROM big_projects"
        )
        self.conn.execute("DROP TABLE big_projects")
        self.conn.execute("ALTER TABLE big_projects_new RENAME TO big_projects")
        self.conn.commit()
        self.conn.execute("PRAGMA foreign_keys = ON")

    def _migrate_park_visits_to_travel_entries(self) -> None:
        """`park_visits` (park-only, no state, no story) predates the
        state-first travel journal -- a family already running the old
        National Parks tracker has real visit rows sitting in it. Carry
        each one forward as its own travel entry (state derived from the
        park's own catalog entry) before retiring the old table, so nothing
        logged before this change quietly disappears."""
        has_old_table = self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='park_visits'"
        ).fetchone()
        if not has_old_table:
            return
        from compass import national_parks as parks

        for row in _rows(self.conn.execute("SELECT * FROM park_visits")):
            park = parks.park_by_key(row["park_key"])
            state = parks.STATE_ABBR.get(park.states.split("/")[0], "") if park else ""
            title = park.name if park else row["park_key"]
            self.conn.execute(
                "INSERT INTO travel_entries "
                "(student_id, state, park_key, title, story, visited_on, created_at) "
                "VALUES (?, ?, ?, ?, '', ?, ?)",
                (
                    row["student_id"],
                    state,
                    row["park_key"],
                    title,
                    row["visited_on"],
                    row["created_at"],
                ),
            )
        self.conn.execute("DROP TABLE park_visits")

    def _migrate_interests_string_to_list(self) -> None:
        """`students.interests` used to be one free-text blob typed into a
        small textarea; carry any existing text into student_interests
        (split on commas, or kept whole if there weren't any) before the
        column is retired, so nothing a family already typed in is lost.

        Clearing the column's *content* is what actually makes this
        idempotent, not the DROP COLUMN below -- on a SQLite build too old
        to support dropping a column, the DROP silently no-ops (caught
        below) and the column sticks around forever, but every column blob
        having already been blanked out means the next `migrate()` (every
        app start) reads nothing but empty strings and re-inserts nothing,
        rather than duplicating the same rows into student_interests once
        per restart.
        """
        existing_columns = {
            row["name"] for row in self.conn.execute("PRAGMA table_info(students)")
        }
        if "interests" not in existing_columns:
            return
        for row in _rows(self.conn.execute("SELECT id, interests FROM students")):
            blob = (row["interests"] or "").strip()
            for item in blob.split(","):
                item = item.strip()
                if item:
                    self.conn.execute(
                        "INSERT INTO student_interests (student_id, text) VALUES (?, ?)",
                        (row["id"], item),
                    )
        self.conn.execute("UPDATE students SET interests = ''")
        try:
            self.conn.execute("ALTER TABLE students DROP COLUMN interests")
        except sqlite3.OperationalError:
            pass  # older SQLite without DROP COLUMN support -- harmless if left behind

    def _migrate_journal_entries_allow_multiple_per_day(self) -> None:
        """journal_entries originally had UNIQUE (student_id, entry_date), so
        a second same-day check-in overwrote the first. Families running that
        version have rows saved under it; SQLite can't just drop a
        constraint, so this rebuilds the table without it, keeping every row
        that's already there."""
        table = _row(
            self.conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='journal_entries'"
            )
        )
        if table is None or "UNIQUE" not in (table["sql"] or ""):
            return  # no table yet, or already rebuilt without the constraint
        self.conn.execute("ALTER TABLE journal_entries RENAME TO journal_entries_old")
        self.conn.execute(
            "CREATE TABLE journal_entries ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,"
            "entry_date TEXT NOT NULL,"
            "feeling TEXT NOT NULL,"
            "note TEXT NOT NULL DEFAULT '',"
            "created_at TEXT NOT NULL DEFAULT (datetime('now'))"
            ")"
        )
        self.conn.execute(
            "INSERT INTO journal_entries "
            "(id, student_id, entry_date, feeling, note, created_at) "
            "SELECT id, student_id, entry_date, feeling, note, created_at "
            "FROM journal_entries_old"
        )
        self.conn.execute("DROP TABLE journal_entries_old")
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_journal_entries_student "
            "ON journal_entries (student_id, entry_date)"
        )

    def _migrate_books_allow_upcoming_status(self) -> None:
        """books.status had a CHECK constraint predating 'upcoming' (a
        second-half book queued but not yet the one current_book() returns)
        and there was no `term` column at all -- SQLite can't ALTER a CHECK
        constraint in place, so this rebuilds the table with both added,
        keeping every row (same id, so vocabulary.source_book_id's foreign
        key still points at the right one).

        Built new-name-first rather than rename-old-then-recreate, same
        reasoning as _migrate_activities_allow_projects_tier: renaming
        `books` away would leave vocabulary's foreign key permanently
        pointing at `books_old`."""
        table = _row(
            self.conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='books'"
            )
        )
        if table is None or "'upcoming'" in (table["sql"] or ""):
            return  # no table yet, or already rebuilt with the new status/column
        # Unlike _migrate_activities_allow_projects_tier (which runs first,
        # right after executescript's own commit), this one runs later in
        # migrate() -- an earlier migration may have left a transaction open,
        # and the foreign_keys pragma silently no-ops mid-transaction.
        self.conn.commit()
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.conn.execute(
            "CREATE TABLE books_new ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,"
            "title TEXT NOT NULL,"
            "author TEXT NOT NULL DEFAULT '',"
            "reading_level TEXT NOT NULL DEFAULT '',"
            "total_pages INTEGER,"
            "current_page INTEGER NOT NULL DEFAULT 0,"
            "status TEXT NOT NULL DEFAULT 'reading' "
            "CHECK (status IN ('reading', 'finished', 'abandoned', 'upcoming')),"
            "term TEXT CHECK (term IN ('first_half', 'second_half')),"
            "started_on TEXT,"
            "finished_on TEXT,"
            "notes TEXT NOT NULL DEFAULT '',"
            "created_at TEXT NOT NULL DEFAULT (datetime('now'))"
            ")"
        )
        self.conn.execute(
            "INSERT INTO books_new "
            "(id, student_id, title, author, reading_level, total_pages, current_page, "
            " status, started_on, finished_on, notes, created_at) "
            "SELECT id, student_id, title, author, reading_level, total_pages, current_page, "
            "status, started_on, finished_on, notes, created_at FROM books"
        )
        self.conn.execute("DROP TABLE books")
        self.conn.execute("ALTER TABLE books_new RENAME TO books")
        self.conn.commit()
        self.conn.execute("PRAGMA foreign_keys = ON")

    def _migrate_lessons_allow_review_states(self) -> None:
        """lessons.status had a CHECK predating 'submitted'/'needs_revision' --
        the two states in the submit-and-review gate (see GUIDE.md's
        "Submit and review" section). SQLite can't ALTER a CHECK constraint
        in place, so this rebuilds the table with both added, same
        reasoning and same new-name-first order as
        _migrate_books_allow_upcoming_status: quiz_attempts,
        writing_response_versions, and activities.lesson_id all reference
        `lessons(id)`, and every row keeps its original id.

        Also backfills the one behavior change this introduces: a lesson
        he'd already self-reported done (metadata.student_done_on) but
        that was still sitting in 'planned' -- exactly Activity Log's old
        "he's done -- needs logging" bucket -- becomes 'submitted', so it
        lands in the new review queue instead of silently reappearing as
        his current lesson once the old student_done_on-only check is
        replaced by one that reads status.
        """
        table = _row(
            self.conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='lessons'"
            )
        )
        if table is None or "'submitted'" in (table["sql"] or ""):
            return  # no table yet, or already rebuilt with the new states
        self.conn.commit()
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.conn.execute(
            "CREATE TABLE lessons_new ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,"
            "agent TEXT NOT NULL,"
            "subject TEXT NOT NULL,"
            "topic TEXT NOT NULL,"
            "title TEXT NOT NULL,"
            "strategy TEXT NOT NULL DEFAULT '',"
            "rationale TEXT NOT NULL DEFAULT '',"
            "payload TEXT NOT NULL,"
            "metadata TEXT NOT NULL DEFAULT '{}',"
            "status TEXT NOT NULL DEFAULT 'planned' "
            "CHECK (status IN ('planned', 'submitted', 'needs_revision', 'completed', 'skipped')),"
            "created_at TEXT NOT NULL DEFAULT (datetime('now'))"
            ")"
        )
        self.conn.execute(
            "INSERT INTO lessons_new "
            "(id, student_id, agent, subject, topic, title, strategy, rationale, "
            " payload, metadata, status, created_at) "
            "SELECT id, student_id, agent, subject, topic, title, strategy, rationale, "
            "payload, metadata, status, created_at FROM lessons"
        )
        self.conn.execute("DROP TABLE lessons")
        self.conn.execute("ALTER TABLE lessons_new RENAME TO lessons")
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_lessons_student "
            "ON lessons (student_id, created_at DESC)"
        )
        self.conn.execute(
            "UPDATE lessons SET status = 'submitted' "
            "WHERE status = 'planned' "
            "AND json_extract(metadata, '$.student_done_on') IS NOT NULL"
        )
        self.conn.commit()
        self.conn.execute("PRAGMA foreign_keys = ON")

    def _backfill_life_skill_content(self) -> None:
        """Fill in `description`/`materials` for catalog skills seeded before
        that text existed -- `seed_life_skills` only ever runs once per
        student, so a checklist seeded in an earlier build stays blank
        forever otherwise. Matched by exact title, and only when the field is
        still blank, so a parent's own edit is never overwritten."""
        for _, title, _, description, materials, _ in LIFE_SKILL_CATALOG:
            self.conn.execute(
                "UPDATE life_skills SET description = ? "
                "WHERE title = ? AND description = ''",
                (description, title),
            )
            self.conn.execute(
                "UPDATE life_skills SET materials = ? "
                "WHERE title = ? AND materials = ''",
                (materials, title),
            )

    def _backfill_life_skill_credits(self) -> None:
        """Log instructional time for any life skill that was marked complete
        before completing one started crediting hours.

        A completed life skill IS occupational-education coverage, but for a
        long time marking one done only stamped `completed_on` -- so a family
        that finished several still saw Occupational Education sitting at 0 on
        the Compliance page (reported more than once). `complete_life_skill`
        now logs the hours going forward, but only on the not-done -> done
        transition, so skills finished earlier never got them. This credits
        those, once: for every completed skill with no life-skills activity yet
        logged against it, it logs a default block on the day it was completed.

        Idempotent, and safe alongside the "Log time on a life skill" form:
        both that form and `complete_life_skill` log with source='life_skills'
        and the skill's own title, so a skill that already has real logged
        hours is skipped here rather than double-counted."""
        rows = self.conn.execute(
            "SELECT * FROM life_skills "
            "WHERE completed_on IS NOT NULL AND completed_on != ''"
        ).fetchall()
        for row in rows:
            skill = dict(row)
            already = self.conn.execute(
                "SELECT 1 FROM activities "
                "WHERE student_id = ? AND source = 'life_skills' AND title = ? LIMIT 1",
                (skill["student_id"], skill["title"]),
            ).fetchone()
            if already:
                continue
            subject = skill.get("credit_subject") or "occupational_education"
            self.log_activity(
                student_id=skill["student_id"],
                title=skill["title"],
                tier=config.TIER_LIFE_SKILLS,
                primary_subject=subject,
                minutes=config.LIFE_SKILL_DEFAULT_MINUTES,
                subject_credits={subject: config.LIFE_SKILL_DEFAULT_MINUTES},
                occurred_on=skill["completed_on"],
                description=f"Completed the '{skill['title']}' life skill.",
                source="life_skills",
            )

    def _backfill_project_step_credits(self) -> None:
        """Credit hours for every already-completed Big Project step that never
        got them (before completion started logging). Idempotent -- the per-step
        log guards on source+title, so a step with real hours is left alone."""
        for row in self.conn.execute(
            "SELECT id FROM project_steps "
            "WHERE completed_on IS NOT NULL AND completed_on != ''"
        ).fetchall():
            self._log_project_step_hours(row["id"])

    def _backfill_coding_credits(self) -> None:
        """The coding-module counterpart to `_backfill_project_step_credits`."""
        for row in self.conn.execute(
            "SELECT id FROM coding_modules "
            "WHERE completed_on IS NOT NULL AND completed_on != ''"
        ).fetchall():
            self._log_coding_module_hours(row["id"])

    def _backfill_life_skill_catalog(self) -> None:
        """Top up an already-seeded checklist with any catalog entries it's
        missing -- `seed_life_skills` only fires once per student, so a
        family that seeded before the catalog grew (the 13 "unlocked later"
        entries) would otherwise never see them at all, active or not.
        New entries always land inactive, regardless of their catalog
        default, since a parent who already curated their active set didn't
        ask for anything new to suddenly appear on the student's page."""
        for row in self.conn.execute("SELECT id FROM students"):
            student_id = row["id"]
            existing_titles = {
                r["title"]
                for r in self.conn.execute(
                    "SELECT title FROM life_skills WHERE student_id = ?", (student_id,)
                )
            }
            if not existing_titles:
                continue  # never seeded at all -- seed_life_skills handles that path
            for order, (category, title, subject, description, materials, _) in enumerate(
                LIFE_SKILL_CATALOG
            ):
                if title in existing_titles:
                    continue
                self.conn.execute(
                    "INSERT INTO life_skills "
                    "(student_id, category, title, credit_subject, description, "
                    "materials, active, sort_order) VALUES (?, ?, ?, ?, ?, ?, 0, ?)",
                    (student_id, category, title, subject, description, materials, order),
                )

    def _backfill_coding_module_catalog(self) -> None:
        """Same reasoning as `_backfill_life_skill_catalog`: `seed_coding_modules`
        only ever fires once per student, so a family that seeded before the
        catalog grew needs the newer modules added here instead. New entries
        always land inactive, regardless of their catalog default -- a
        parent who already curated their active set didn't ask for anything
        new to suddenly appear on the student's page."""
        for row in self.conn.execute("SELECT id FROM students"):
            student_id = row["id"]
            existing_titles = {
                r["title"]
                for r in self.conn.execute(
                    "SELECT title FROM coding_modules WHERE student_id = ?", (student_id,)
                )
            }
            if not existing_titles:
                continue  # never seeded at all -- seed_coding_modules handles that path
            for order, (category, title, subject, description, materials, _) in enumerate(
                CODING_MODULE_CATALOG
            ):
                if title in existing_titles:
                    continue
                self.conn.execute(
                    "INSERT INTO coding_modules "
                    "(student_id, category, title, credit_subject, description, "
                    "materials, active, sort_order) VALUES (?, ?, ?, ?, ?, ?, 0, ?)",
                    (student_id, category, title, subject, description, materials, order),
                )

    # -- settings -------------------------------------------------------------

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        row = _row(self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)))
        if row is None:
            return default if default is not None else config.DEFAULT_SETTINGS.get(key)
        return row["value"]

    def get_int_setting(self, key: str) -> int:
        raw = self.get_setting(key)
        try:
            return int(float(raw))
        except (TypeError, ValueError):
            return int(float(config.DEFAULT_SETTINGS[key]))

    def set_setting(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )
        self.conn.commit()

    # -- students -------------------------------------------------------------

    def list_students(self) -> list[dict[str, Any]]:
        return _rows(self.conn.execute("SELECT * FROM students ORDER BY id"))

    def get_student(self, student_id: int) -> dict[str, Any] | None:
        return _row(self.conn.execute("SELECT * FROM students WHERE id = ?", (student_id,)))

    def create_student(self, name: str, grade: str, age: int | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO students (name, grade, age) VALUES (?, ?, ?)",
            (name, grade, age),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def update_student(self, student_id: int, **fields: Any) -> None:
        allowed = {"name", "grade", "age"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return
        assignments = ", ".join(f"{k} = ?" for k in updates)
        self.conn.execute(
            f"UPDATE students SET {assignments} WHERE id = ?",
            (*updates.values(), student_id),
        )
        self.conn.commit()

    def ensure_default_student(self) -> dict[str, Any]:
        """First-run convenience: seed the student described in the design doc."""
        students = self.list_students()
        if students:
            return students[0]
        student_id = self.create_student(name="Student", grade="8", age=13)
        return self.get_student(student_id)  # type: ignore[return-value]

    # -- interests --------------------------------------------------------------

    def add_interest(self, student_id: int, text: str) -> int:
        cur = self.conn.execute(
            "INSERT INTO student_interests (student_id, text) VALUES (?, ?)",
            (student_id, text),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def list_interests(self, student_id: int) -> list[dict[str, Any]]:
        return _rows(
            self.conn.execute(
                "SELECT * FROM student_interests WHERE student_id = ? ORDER BY id",
                (student_id,),
            )
        )

    def delete_interest(self, interest_id: int) -> None:
        self.conn.execute("DELETE FROM student_interests WHERE id = ?", (interest_id,))
        self.conn.commit()

    def interests_text(self, student_id: int) -> str:
        """Comma-joined interests, for feeding into an agent's system prompt."""
        return ", ".join(i["text"] for i in self.list_interests(student_id))

    # -- math mastery ---------------------------------------------------------

    def mastery_map(self, student_id: int) -> dict[str, dict[str, Any]]:
        rows = _rows(
            self.conn.execute("SELECT * FROM skill_mastery WHERE student_id = ?", (student_id,))
        )
        return {r["skill_id"]: r for r in rows}

    def mastered_skills(self, student_id: int) -> set[str]:
        return {
            r["skill_id"]
            for r in _rows(
                self.conn.execute(
                    "SELECT skill_id FROM skill_mastery "
                    "WHERE student_id = ? AND status = 'mastered'",
                    (student_id,),
                )
            )
        }

    def mastered_skill_dates(self, student_id: int) -> list[str]:
        """The `assessed_on` date of every mastered skill (skipping any with no
        date recorded) -- what the weekly XP strip needs to place a mastered
        skill on the day it happened, rather than just counting them all as
        `mastered_skills` does."""
        return [
            r["assessed_on"]
            for r in _rows(
                self.conn.execute(
                    "SELECT assessed_on FROM skill_mastery "
                    "WHERE student_id = ? AND status = 'mastered' "
                    "AND assessed_on IS NOT NULL",
                    (student_id,),
                )
            )
        ]

    def set_mastery(
        self,
        student_id: int,
        skill_id: str,
        status: str,
        score: float | None = None,
        notes: str = "",
        assessed_on: str | None = None,
    ) -> None:
        if status not in ("not_started", "in_progress", "mastered"):
            raise ValueError(f"invalid mastery status: {status}")
        self.conn.execute(
            """
            INSERT INTO skill_mastery
                (student_id, skill_id, status, score, notes, assessed_on, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, datetime('now'))
            ON CONFLICT(student_id, skill_id) DO UPDATE SET
                status = excluded.status,
                score = excluded.score,
                notes = excluded.notes,
                assessed_on = excluded.assessed_on,
                updated_at = datetime('now')
            """,
            (
                student_id,
                skill_id,
                status,
                score,
                notes,
                assessed_on or date.today().isoformat(),
            ),
        )
        self.conn.commit()

    # -- topic web (spiderweb strategies) -------------------------------------

    def add_web_node(
        self,
        student_id: int,
        agent: str,
        topic: str,
        rationale: str = "",
        location: str = "",
        parent_id: int | None = None,
        depth: int = 0,
    ) -> int:
        cur = self.conn.execute(
            "INSERT INTO topic_web "
            "(student_id, agent, topic, rationale, location, parent_id, depth) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (student_id, agent, topic, rationale, location, parent_id, depth),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def unexplored_web_nodes(
        self, student_id: int, agent: str, location: str | None = None
    ) -> list[dict[str, Any]]:
        """Candidate next topics, location-relevant ones first, then shallowest."""
        rows = _rows(
            self.conn.execute(
                "SELECT * FROM topic_web "
                "WHERE student_id = ? AND agent = ? AND explored_on IS NULL "
                "ORDER BY depth ASC, id ASC",
                (student_id, agent),
            )
        )
        if location:
            needle = location.strip().lower()
            rows.sort(key=lambda r: 0 if needle and needle in r["location"].lower() else 1)
        return rows

    def explored_topics(self, student_id: int, agent: str) -> list[str]:
        return [
            r["topic"]
            for r in _rows(
                self.conn.execute(
                    "SELECT topic FROM topic_web "
                    "WHERE student_id = ? AND agent = ? AND explored_on IS NOT NULL "
                    "ORDER BY explored_on DESC",
                    (student_id, agent),
                )
            )
        ]

    def mark_web_node_explored(self, node_id: int) -> None:
        self.conn.execute(
            "UPDATE topic_web SET explored_on = date('now') WHERE id = ?", (node_id,)
        )
        self.conn.commit()

    def get_web_node(self, node_id: int) -> dict[str, Any] | None:
        return _row(self.conn.execute("SELECT * FROM topic_web WHERE id = ?", (node_id,)))

    def delete_web_node(self, node_id: int) -> None:
        """Drop a branch nobody intends to follow.

        Children are re-parented by the schema's ON DELETE SET NULL rather than
        cascading — a grandchild topic is still a perfectly good lesson, and
        deleting a branch shouldn't silently take a subtree with it.
        """
        self.conn.execute("DELETE FROM topic_web WHERE id = ?", (node_id,))
        self.conn.commit()

    def web_nodes(self, student_id: int, agent: str) -> list[dict[str, Any]]:
        return _rows(
            self.conn.execute(
                "SELECT * FROM topic_web WHERE student_id = ? AND agent = ? ORDER BY id",
                (student_id, agent),
            )
        )

    # -- books ----------------------------------------------------------------

    def list_books(self, student_id: int, status: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM books WHERE student_id = ?"
        params: list[Any] = [student_id]
        if status:
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY (status = 'reading') DESC, id DESC"
        return _rows(self.conn.execute(sql, params))

    def current_book(self, student_id: int) -> dict[str, Any] | None:
        return _row(
            self.conn.execute(
                "SELECT * FROM books WHERE student_id = ? AND status = 'reading' "
                "ORDER BY id DESC LIMIT 1",
                (student_id,),
            )
        )

    def add_book(
        self,
        student_id: int,
        title: str,
        author: str = "",
        reading_level: str = "",
        total_pages: int | None = None,
        notes: str = "",
        term: str | None = None,
        status: str = "reading",
    ) -> int:
        """`term` tags a book to a half of the school year
        ('first_half'/'second_half') for a family running two books, one per
        half; leave it `None` for an ad hoc pick with no such split -- the
        old, still-default behavior. Pass `status='upcoming'` to add a
        second-half book now without making it the one current_book()
        returns yet; started_on is only stamped for a book that starts
        reading immediately, since an upcoming book gets its own
        started_on once promote_upcoming_book actually starts it."""
        cur = self.conn.execute(
            "INSERT INTO books "
            "(student_id, title, author, reading_level, total_pages, notes, "
            " term, status, started_on) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                student_id, title, author, reading_level, total_pages, notes,
                term, status, date.today().isoformat() if status == "reading" else None,
            ),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def upcoming_book(self, student_id: int) -> dict[str, Any] | None:
        """The book queued for later in the year, if any -- see
        current_book for the one actually in use right now."""
        return _row(
            self.conn.execute(
                "SELECT * FROM books WHERE student_id = ? AND status = 'upcoming' "
                "ORDER BY id ASC LIMIT 1",
                (student_id,),
            )
        )

    def promote_upcoming_book(self, student_id: int, book_id: int) -> None:
        """Makes `book_id` (assumed status='upcoming') the current book:
        whatever's currently 'reading' is marked finished, and this one
        starts. Not tied to any date -- a parent can call this the moment
        he actually finishes the first book, whether that's early, on
        schedule, or late."""
        self.conn.execute(
            "UPDATE books SET status = 'finished', finished_on = date('now') "
            "WHERE student_id = ? AND status = 'reading'",
            (student_id,),
        )
        self.conn.execute(
            "UPDATE books SET status = 'reading', started_on = date('now') WHERE id = ?",
            (book_id,),
        )
        self.conn.commit()

    def update_book(self, book_id: int, **fields: Any) -> None:
        allowed = {
            "title",
            "author",
            "reading_level",
            "total_pages",
            "current_page",
            "pages_per_day",
            "reading_days",
            "status",
            "notes",
            "finished_on",
            "ai_summary",
        }
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return
        if updates.get("status") == "finished" and "finished_on" not in updates:
            updates["finished_on"] = date.today().isoformat()
        assignments = ", ".join(f"{k} = ?" for k in updates)
        self.conn.execute(
            f"UPDATE books SET {assignments} WHERE id = ?", (*updates.values(), book_id)
        )
        self.conn.commit()

    def reading_log_on(
        self, student_id: int, book_id: int, entry_date: str
    ) -> dict[str, Any] | None:
        """His reading row for one book on one day, or None if he hasn't logged
        any pages for it yet that day -- what the Home tile reads to freeze
        today's start page and tell whether he's hit the day's target."""
        return _row(
            self.conn.execute(
                "SELECT * FROM reading_log WHERE student_id = ? AND book_id = ? "
                "AND entry_date = ?",
                (student_id, book_id, entry_date),
            )
        )

    def log_reading(
        self, student_id: int, book_id: int, page_reached: int, entry_date: str
    ) -> None:
        """Record the page he's reached in a book today and move the book's
        `current_page` there. The day's `start_page` is set once, the first time
        he logs that day (from wherever the book was), and preserved on later
        saves the same day -- so today's target stays anchored to where he began
        the day, not wherever he's since read to. No-op for an unknown book."""
        book = _row(self.conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)))
        if book is None:
            return
        page_reached = max(0, int(page_reached))
        existing = self.reading_log_on(student_id, book_id, entry_date)
        start_page = existing["start_page"] if existing else int(book["current_page"] or 0)
        self.conn.execute(
            "INSERT INTO reading_log (student_id, book_id, entry_date, start_page, end_page) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(student_id, book_id, entry_date) DO UPDATE SET end_page = excluded.end_page",
            (student_id, book_id, entry_date, start_page, page_reached),
        )
        self.conn.execute(
            "UPDATE books SET current_page = ? WHERE id = ?", (page_reached, book_id)
        )
        self.conn.commit()
        # His daily reading counts toward the hour floor: log a block of Reading
        # time the FIRST time he logs any pages for this book today (existing is
        # None), never again on later same-day saves -- so reporting a page twice
        # doesn't double-credit the hours.
        if existing is None:
            self.log_activity(
                student_id=student_id,
                title=f"Reading — {book['title']}",
                tier=config.TIER_CORE,
                primary_subject="reading",
                minutes=config.READING_DEFAULT_MINUTES,
                subject_credits={"reading": config.READING_DEFAULT_MINUTES},
                occurred_on=entry_date,
                description=f"Independent reading of {book['title']}.",
                source="reading",
            )

    # -- vocabulary (Leitner spaced repetition) -------------------------------

    def add_vocabulary(
        self,
        student_id: int,
        word: str,
        definition: str = "",
        source_book_id: int | None = None,
    ) -> None:
        self.conn.execute(
            "INSERT INTO vocabulary "
            "(student_id, word, definition, source_book_id, box, next_review_on) "
            "VALUES (?, ?, ?, ?, 1, date('now', '+1 day')) "
            "ON CONFLICT(student_id, word) DO UPDATE SET "
            "  definition = CASE WHEN excluded.definition != '' "
            "               THEN excluded.definition ELSE vocabulary.definition END",
            (student_id, word.strip(), definition, source_book_id),
        )
        self.conn.commit()

    def vocabulary_due(self, student_id: int, limit: int = 12) -> list[dict[str, Any]]:
        return _rows(
            self.conn.execute(
                "SELECT * FROM vocabulary WHERE student_id = ? AND next_review_on <= date('now') "
                "ORDER BY box ASC, next_review_on ASC LIMIT ?",
                (student_id, limit),
            )
        )

    def list_vocabulary(self, student_id: int) -> list[dict[str, Any]]:
        return _rows(
            self.conn.execute(
                "SELECT * FROM vocabulary WHERE student_id = ? "
                "ORDER BY next_review_on ASC, word ASC",
                (student_id,),
            )
        )

    def record_vocabulary_review(self, vocab_id: int, correct: bool) -> None:
        row = _row(self.conn.execute("SELECT * FROM vocabulary WHERE id = ?", (vocab_id,)))
        if row is None:
            return
        box = min(row["box"] + 1, 5) if correct else 1
        interval = LEITNER_INTERVALS[box]
        next_review = (date.today() + timedelta(days=interval)).isoformat()
        self.conn.execute(
            "UPDATE vocabulary SET box = ?, next_review_on = ?, "
            "times_correct = times_correct + ?, times_missed = times_missed + ? "
            "WHERE id = ?",
            (box, next_review, 1 if correct else 0, 0 if correct else 1, vocab_id),
        )
        # A per-answer row so a parent can see what he actually did in the words
        # game today -- which words, and whether he got each one -- rather than
        # only the cumulative counters, which never say "today." Word is stored
        # inline so the record survives a later edit or deletion of the word.
        self.conn.execute(
            "INSERT INTO vocab_review_attempts "
            "(student_id, vocab_id, word, correct, reviewed_on) VALUES (?, ?, ?, ?, ?)",
            (row["student_id"], vocab_id, row["word"], 1 if correct else 0,
             date.today().isoformat()),
        )
        self.conn.commit()

    def vocab_attempts_on(self, student_id: int, entry_date: str) -> list[dict[str, Any]]:
        """Every word he answered in the words game on `entry_date`, oldest
        first -- the parent-facing "what did he actually do today" behind the
        one-per-day practiced flag. Each row carries the word and whether he got
        it (an already-seen word answered twice in a sitting shows both tries)."""
        return _rows(
            self.conn.execute(
                "SELECT * FROM vocab_review_attempts "
                "WHERE student_id = ? AND reviewed_on = ? ORDER BY id ASC",
                (student_id, entry_date),
            )
        )

    def vocab_activity_rollup(
        self, student_id: int, start_date: str, end_date: str
    ) -> list[dict[str, Any]]:
        """A per-day tally of words-game answers across an inclusive date range,
        most recent day first -- the parent's recent-activity rollup on top of
        the per-answer log. Only days he actually answered something appear;
        each row is {reviewed_on, answered, correct}."""
        return _rows(
            self.conn.execute(
                "SELECT reviewed_on, COUNT(*) AS answered, "
                "SUM(correct) AS correct FROM vocab_review_attempts "
                "WHERE student_id = ? AND reviewed_on BETWEEN ? AND ? "
                "GROUP BY reviewed_on ORDER BY reviewed_on DESC",
                (student_id, start_date, end_date),
            )
        )

    # -- spelling (the self-running Spelling track) ---------------------------

    def add_spelling_word(
        self, student_id: int, word: str, clue: str = "", tier: str = "on",
        *, definition: str = "", syllables: str = "", word_parts: str = "",
        memory_trick: str = "",
    ) -> int:
        """Add one generated spelling word to his pool. New words start due today
        (box 1). A word already in the pool is left as-is (duplicates ignored).
        The optional study fields (meaning, syllable breakdown, word-parts, memory
        trick) power the 'study this word' step; they're fine left blank."""
        tier = tier if tier in ("easier", "on", "stretch") else "on"
        cur = self.conn.execute(
            "INSERT INTO spelling_words "
            "(student_id, word, clue, tier, box, next_review_on, "
            " definition, syllables, word_parts, memory_trick) "
            "VALUES (?, ?, ?, ?, 1, date('now'), ?, ?, ?, ?) "
            "ON CONFLICT(student_id, word) DO NOTHING",
            # Stored lowercase so the pool dedups case-insensitively (the generator
            # already lowercases; a hand-added "Separate" shouldn't double "separate").
            (student_id, word.strip().lower(), clue.strip(), tier,
             definition.strip(), syllables.strip(), word_parts.strip(),
             memory_trick.strip()),
        )
        self.conn.commit()
        return int(cur.lastrowid or 0)

    def list_spelling_words(
        self, student_id: int, include_retired: bool = False
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM spelling_words WHERE student_id = ?"
        if not include_retired:
            query += " AND retired = 0"
        query += " ORDER BY retired, box, next_review_on, word"
        return _rows(self.conn.execute(query, (student_id,)))

    def spelling_mastered_count(self, student_id: int) -> int:
        """How many words he's genuinely MASTERED -- reached box 5 and retired out
        of rotation. A word retired by a level rebuild (box < 5) does NOT count, so
        this is a true 'learned it' tally for his belts and progress bar."""
        row = _row(self.conn.execute(
            "SELECT COUNT(*) AS n FROM spelling_words "
            "WHERE student_id = ? AND retired = 1 AND box >= 5",
            (student_id,),
        )) or {}
        return int(row.get("n") or 0)

    def spelling_practice_dates(self, student_id: int, limit: int = 60) -> list[str]:
        """The distinct days he practiced spelling (any daily/quiz answer), most
        recent first -- the raw material for his practice streak."""
        rows = _rows(self.conn.execute(
            "SELECT DISTINCT happened_on FROM spelling_attempts "
            "WHERE student_id = ? ORDER BY happened_on DESC LIMIT ?",
            (student_id, limit),
        ))
        return [r["happened_on"] for r in rows]

    def spelling_pool_counts(self, student_id: int) -> dict[str, int]:
        """How many words he has total, still in rotation (active), and due today
        -- what the top-up logic reads to decide whether to generate more."""
        row = _row(self.conn.execute(
            "SELECT COUNT(*) AS total, "
            "COALESCE(SUM(CASE WHEN retired = 0 THEN 1 ELSE 0 END), 0) AS active, "
            "COALESCE(SUM(CASE WHEN retired = 0 AND next_review_on <= date('now') "
            "          THEN 1 ELSE 0 END), 0) AS due "
            "FROM spelling_words WHERE student_id = ?",
            (student_id,),
        )) or {}
        return {
            "total": int(row.get("total") or 0),
            "active": int(row.get("active") or 0),
            "due": int(row.get("due") or 0),
        }

    def reset_spelling_pool(self, student_id: int) -> int:
        """Retire every active word so the next top-up rebuilds the list fresh --
        used when a parent changes the spelling level and wants his current words
        swapped for ones at the new level today, not just as the old ones age out.
        Retiring (not deleting) keeps his attempt history and grade intact. Returns
        how many were retired."""
        cur = self.conn.execute(
            "UPDATE spelling_words SET retired = 1 WHERE student_id = ? AND retired = 0",
            (student_id,),
        )
        self.conn.commit()
        return int(cur.rowcount or 0)

    def spelling_due(self, student_id: int, limit: int = 5) -> list[dict[str, Any]]:
        """Today's words for the daily card: active words due for review (new
        words are due immediately), shakiest first (lowest box)."""
        return _rows(self.conn.execute(
            "SELECT * FROM spelling_words WHERE student_id = ? AND retired = 0 "
            "AND next_review_on <= date('now') "
            "ORDER BY box ASC, next_review_on ASC, id ASC LIMIT ?",
            (student_id, limit),
        ))

    def record_spelling_attempt(
        self, word_id: int, correct: bool, kind: str = "daily",
        typed: str = "", duration_seconds: int | None = None,
    ) -> None:
        """Leitner update for one word: right climbs a box (box 5 retires it),
        wrong drops it to box 1 so it comes back soon. Also logs a per-answer row
        (word, exactly what he typed, right/wrong, how long the submission took,
        date) so a parent can see his real submission and pacing, not just a tally."""
        row = _row(self.conn.execute(
            "SELECT * FROM spelling_words WHERE id = ?", (word_id,)
        ))
        if row is None:
            return
        box = min(row["box"] + 1, 5) if correct else 1
        interval = LEITNER_INTERVALS[box]
        next_review = (date.today() + timedelta(days=interval)).isoformat()
        retired = 1 if (correct and box >= 5) else 0
        self.conn.execute(
            "UPDATE spelling_words SET box = ?, next_review_on = ?, "
            "times_correct = times_correct + ?, times_missed = times_missed + ?, "
            "retired = ? WHERE id = ?",
            (box, next_review, 1 if correct else 0, 0 if correct else 1, retired, word_id),
        )
        self.conn.execute(
            "INSERT INTO spelling_attempts "
            "(student_id, word, typed, correct, kind, duration_seconds, happened_on) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (row["student_id"], row["word"], (typed or "").strip(), 1 if correct else 0,
             "quiz" if kind == "quiz" else "daily",
             int(duration_seconds) if duration_seconds is not None else None,
             date.today().isoformat()),
        )
        self.conn.commit()

    def spelling_attempts_on(self, student_id: int, day: str) -> list[dict[str, Any]]:
        """Every word he answered on `day` (daily card + quiz), oldest first --
        the detail behind the parent's daily flow."""
        return _rows(self.conn.execute(
            "SELECT * FROM spelling_attempts WHERE student_id = ? AND happened_on = ? "
            "ORDER BY id ASC",
            (student_id, day),
        ))

    def spelling_daily_flow(self, student_id: int, limit: int = 10) -> list[dict[str, Any]]:
        """A per-day tally for the most recent days he practiced -- {happened_on,
        answered, correct, kinds}. Only days he did something appear."""
        return _rows(self.conn.execute(
            "SELECT happened_on, COUNT(*) AS answered, "
            "COALESCE(SUM(correct), 0) AS correct, "
            "GROUP_CONCAT(DISTINCT kind) AS kinds, "
            "MAX(duration_seconds) AS seconds "  # whole-submission time (same on each row)
            "FROM spelling_attempts WHERE student_id = ? "
            "GROUP BY happened_on ORDER BY happened_on DESC LIMIT ?",
            (student_id, limit),
        ))

    def shaky_spelling_words(self, student_id: int, limit: int = 12) -> list[dict[str, Any]]:
        """The words he's been missing -- active words with at least one miss,
        most-missed (then lowest box) first. The parent's 'needs work' list."""
        return _rows(self.conn.execute(
            "SELECT * FROM spelling_words WHERE student_id = ? AND retired = 0 "
            "AND times_missed > 0 ORDER BY times_missed DESC, box ASC, word LIMIT ?",
            (student_id, limit),
        ))

    def spelling_quiz_pool(self, student_id: int, limit: int = 10) -> list[dict[str, Any]]:
        """The words for the weekly quiz -- active words weighted toward the ones
        he's shakiest on (lowest box, then most-missed)."""
        return _rows(self.conn.execute(
            "SELECT * FROM spelling_words WHERE student_id = ? AND retired = 0 "
            "ORDER BY box ASC, times_missed DESC, next_review_on ASC, id ASC LIMIT ?",
            (student_id, limit),
        ))

    def record_spelling_quiz(
        self, student_id: int, correct: int, total: int, taken_on: str | None = None,
        duration_seconds: int | None = None,
    ) -> int:
        taken_on = taken_on or date.today().isoformat()
        cur = self.conn.execute(
            "INSERT INTO spelling_quiz_results "
            "(student_id, taken_on, correct, total, duration_seconds) "
            "VALUES (?, ?, ?, ?, ?)",
            (student_id, taken_on, int(correct), int(total),
             int(duration_seconds) if duration_seconds is not None else None),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def list_spelling_quiz_results(
        self, student_id: int, limit: int = 20
    ) -> list[dict[str, Any]]:
        return _rows(self.conn.execute(
            "SELECT * FROM spelling_quiz_results WHERE student_id = ? "
            "ORDER BY taken_on DESC, id DESC LIMIT ?",
            (student_id, limit),
        ))

    def spelling_quiz_taken_on(self, student_id: int, taken_on: str) -> bool:
        return _row(self.conn.execute(
            "SELECT 1 FROM spelling_quiz_results WHERE student_id = ? AND taken_on = ? LIMIT 1",
            (student_id, taken_on),
        )) is not None

    def clear_spelling_grade(self, student_id: int) -> int:
        """Wipe his Spelling grade by deleting every weekly-quiz score row -- the
        ONLY thing `grade_summary` reads. Deliberately leaves the logged hours
        (activities), the Leitner word progress, and the per-answer attempt history
        alone: it's a grade reset ("the bar was too high on the first rollout"),
        not a progress reset. Returns how many score rows were removed."""
        cur = self.conn.execute(
            "DELETE FROM spelling_quiz_results WHERE student_id = ?", (student_id,)
        )
        self.conn.commit()
        return int(cur.rowcount or 0)

    # -- lessons --------------------------------------------------------------

    def save_lesson(
        self,
        student_id: int,
        agent: str,
        subject: str,
        topic: str,
        title: str,
        payload: dict[str, Any],
        strategy: str = "",
        rationale: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> int:
        cur = self.conn.execute(
            "INSERT INTO lessons "
            "(student_id, agent, subject, topic, title, strategy, rationale, payload, metadata) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                student_id,
                agent,
                subject,
                topic,
                title,
                strategy,
                rationale,
                json.dumps(payload),
                json.dumps(metadata or {}),
            ),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def get_lesson(self, lesson_id: int) -> dict[str, Any] | None:
        row = _row(self.conn.execute("SELECT * FROM lessons WHERE id = ?", (lesson_id,)))
        if row:
            row["payload"] = json.loads(row["payload"])
            row["metadata"] = json.loads(row["metadata"])
        return row

    def update_lesson_content(
        self,
        lesson_id: int,
        *,
        title: str | None = None,
        topic: str | None = None,
        subject: str | None = None,
        payload: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Overwrite selected fields of an existing lesson row -- used to turn a
        Khan course 'shell' in the backlog into a real, filled-in card, and to
        re-credit a Khan unit to a different subject. Only the fields passed are
        changed; student, agent, status and timestamps stay. `metadata`/`payload`
        replace the stored dict wholesale, so a caller reads it, mutates, and
        passes the whole thing back."""
        sets: list[str] = []
        params: list[Any] = []
        if title is not None:
            sets.append("title = ?")
            params.append(title)
        if topic is not None:
            sets.append("topic = ?")
            params.append(topic)
        if subject is not None:
            sets.append("subject = ?")
            params.append(subject)
        if payload is not None:
            sets.append("payload = ?")
            params.append(json.dumps(payload))
        if metadata is not None:
            sets.append("metadata = ?")
            params.append(json.dumps(metadata))
        if not sets:
            return
        params.append(lesson_id)
        self.conn.execute(f"UPDATE lessons SET {', '.join(sets)} WHERE id = ?", params)
        self.conn.commit()

    def list_lessons(
        self, student_id: int, agent: str | None = None, limit: int = 25
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM lessons WHERE student_id = ?"
        params: list[Any] = [student_id]
        if agent:
            sql += " AND agent = ?"
            params.append(agent)
        sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
        params.append(limit)
        rows = _rows(self.conn.execute(sql, params))
        for row in rows:
            row["payload"] = json.loads(row["payload"])
            row["metadata"] = json.loads(row["metadata"])
        return rows

    def lessons_by_status(
        self, student_id: int, statuses: tuple[str, ...]
    ) -> list[dict[str, Any]]:
        """Every lesson in one of `statuses`, newest-created first, with NO count
        cap. The parent's review queue needs this: a submitted lesson is 'waiting
        on you' no matter when it was created, but `list_lessons`'s recency cap
        could push it out of view behind a big batch of freshly-created cards (a
        loaded Khan unit, a week planned as a series), so a turned-in lesson would
        silently never reach the review list. Filtering by status instead of by a
        creation window is what keeps the two ends -- his 'done' count and your
        'to review' list -- looking at the same set of work."""
        if not statuses:
            return []
        placeholders = ",".join("?" for _ in statuses)
        rows = _rows(
            self.conn.execute(
                f"SELECT * FROM lessons WHERE student_id = ? AND status IN ({placeholders}) "
                f"ORDER BY created_at DESC, id DESC",
                (student_id, *statuses),
            )
        )
        for row in rows:
            row["payload"] = json.loads(row["payload"])
            row["metadata"] = json.loads(row["metadata"])
        return rows

    def lessons_for_week(self, student_id: int, week_start: str) -> list[dict[str, Any]]:
        """Every lesson planned for one Monday-anchored week, earliest planned
        day first -- the raw material for both halves of `pages/14_Mission_Control.py`.

        Matched on `metadata.week_start`, not `created_at`: a lesson planned
        on Friday for the following Tuesday still belongs to *that* week's
        plan regardless of when it was actually generated.
        """
        rows = _rows(
            self.conn.execute(
                "SELECT * FROM lessons WHERE student_id = ? "
                "AND json_extract(metadata, '$.week_start') = ? "
                "ORDER BY json_extract(metadata, '$.planned_for'), id",
                (student_id, week_start),
            )
        )
        for row in rows:
            row["payload"] = json.loads(row["payload"])
            row["metadata"] = json.loads(row["metadata"])
        return rows

    # Board `kind` -> its own table, the whitelist set_board_estimate updates.
    # A fixed dict (never a caller-supplied string) so the table name can be
    # interpolated into the UPDATE safely.
    _BOARD_ESTIMATE_TABLES = {
        "lesson": "lessons",
        "life_skill": "life_skills",
        "coding_module": "coding_modules",
        "choice_topic": "choice_topics",
        "project_step": "project_steps",
        "travel_entry": "travel_entries",
    }

    def set_board_estimate(self, kind: str, item_id: int, minutes: int | None) -> None:
        """Set (or clear) a parent's own time estimate for one board story --
        the sprint-points-style pulse-check estimate. `minutes=None` clears the
        override so the card falls back to its rough default (see
        ui.board_item_minutes); any int (including 0) is stored as-is. Unknown
        `kind` is a no-op rather than an error -- the board only ever calls this
        with one of the six it renders."""
        table = self._BOARD_ESTIMATE_TABLES.get(kind)
        if table is None:
            return
        self.conn.execute(
            f"UPDATE {table} SET estimate_minutes = ? WHERE id = ?", (minutes, item_id)
        )
        self.conn.commit()

    def latest_life_skill_plan(self, student_id: int, skill_id: int) -> dict[str, Any] | None:
        """The most recent generated plan for one life skill, if there is one.

        Matched on the metadata rather than the title so that renaming a skill
        doesn't orphan its plan.
        """
        row = _row(
            self.conn.execute(
                "SELECT * FROM lessons WHERE student_id = ? AND agent = 'life_skills' "
                "AND json_extract(metadata, '$.life_skill_id') = ? "
                "ORDER BY created_at DESC, id DESC LIMIT 1",
                (student_id, skill_id),
            )
        )
        if row:
            row["payload"] = json.loads(row["payload"])
            row["metadata"] = json.loads(row["metadata"])
        return row

    def latest_coding_plan(self, student_id: int, module_id: int) -> dict[str, Any] | None:
        """The most recent generated build guide for one coding module, if
        there is one -- same shape and reasoning as latest_life_skill_plan."""
        row = _row(
            self.conn.execute(
                "SELECT * FROM lessons WHERE student_id = ? AND agent = 'coding' "
                "AND json_extract(metadata, '$.coding_module_id') = ? "
                "ORDER BY created_at DESC, id DESC LIMIT 1",
                (student_id, module_id),
            )
        )
        if row:
            row["payload"] = json.loads(row["payload"])
            row["metadata"] = json.loads(row["metadata"])
        return row

    def lesson_usage_between(
        self, student_id: int, start: str, end: str
    ) -> list[dict[str, Any]]:
        """Per-lesson token usage, by *generation* date.

        Generation date, not activity date — a lesson written in March and taught
        in April is billed in March.

        Pulls the `_usage` fields out with SQL rather than loading each payload
        and parsing it in Python. A full school year is several hundred lessons,
        and each payload carries the entire lesson text; deserializing all of it
        to read six integers would make this page crawl by spring.
        """
        return _rows(
            self.conn.execute(
                """
                SELECT
                    agent,
                    date(created_at) AS generated_on,
                    json_extract(payload, '$._usage.model')                       AS model,
                    json_extract(payload, '$._usage.input_tokens')                AS input_tokens,
                    json_extract(payload, '$._usage.output_tokens')               AS output_tokens,
                    json_extract(payload, '$._usage.cache_read_input_tokens')     AS cache_read_input_tokens,
                    json_extract(payload, '$._usage.cache_creation_input_tokens') AS cache_creation_input_tokens,
                    json_extract(payload, '$._usage.web_searches')                AS web_searches
                FROM lessons
                WHERE student_id = ? AND date(created_at) BETWEEN ? AND ?
                ORDER BY created_at DESC, id DESC
                """,
                (student_id, start, end),
            )
        )

    # The four graded Tier 1 subjects a Rewind review draws its callbacks from
    # -- mirrors gradebook.GRADED_AGENTS, kept as a literal here to avoid a
    # module import cycle (gradebook reads the DB, not the other way round).
    _REVIEWABLE_AGENTS = ("math", "science", "english", "history")

    def completed_lessons_for_review(self, student_id: int) -> list[dict[str, Any]]:
        """The already-finished lessons a parent can pull into a Rewind review --
        every completed Tier 1 lesson (math/science/english/history), newest
        first, with just the fields the picker and the review prompt need
        (title, topic, objectives, when it was done). Deliberately light: it
        reads the objectives out with SQL rather than deserializing each full
        lesson payload, the same reasoning `lesson_usage_between` gives.

        A generated Rewind review is itself a lesson, but under the `rewind`
        agent, so it never shows up here as its own review material.

        Khan cards (agent `khan`) are reviewable too -- their whole point is
        volume of practice a parent wants to build cumulative recall on -- so they
        join the four core agents here (but NOT in `core_lessons_done_on`, which
        is the academic-day count, since a Khan card can be any subject).
        """
        reviewable = (*self._REVIEWABLE_AGENTS, "khan")
        placeholders = ",".join("?" for _ in reviewable)
        rows = _rows(
            self.conn.execute(
                f"""
                SELECT
                    id, agent, subject, topic, title,
                    date(created_at) AS created_on,
                    json_extract(metadata, '$.student_done_on') AS done_on,
                    json_extract(payload, '$.learning_objectives') AS objectives
                FROM lessons
                WHERE student_id = ? AND status = 'completed'
                  AND agent IN ({placeholders})
                ORDER BY created_at DESC, id DESC
                """,
                (student_id, *reviewable),
            )
        )
        for row in rows:
            raw = row.pop("objectives", None)
            try:
                parsed = json.loads(raw) if raw else []
            except (ValueError, TypeError):
                parsed = []
            row["learning_objectives"] = [str(o) for o in parsed] if isinstance(parsed, list) else []
            # The date the picker shows: when he actually finished it, falling
            # back to when it was generated for older lessons never stamped done.
            row["reviewed_on"] = row.get("done_on") or row.get("created_on")
        return rows

    def core_lessons_done_on(self, student_id: int, day: str) -> int:
        """How many core academic lessons he marked done on `day` -- his own 'did
        the work' signal (student_done_on), whether or not a parent has reviewed
        it yet. The core half of the daily-pacing 'enough for today' count.

        Counts the four graded-subject agents, plus any Khan card whose subject
        is a core academic one (config.CORE_ACADEMIC_SUBJECTS) -- Khan carries a
        lot of the core work now, so a Khan math/science/reading card should move
        the daily count exactly like an AI-generated lesson in that subject. A
        Khan card in a non-core subject counts as enrichment instead (see
        enrichment_done_on), so no Khan card is ever missed by the pacing."""
        placeholders = ",".join("?" for _ in self._REVIEWABLE_AGENTS)
        row = self.conn.execute(
            f"SELECT COUNT(*) AS n FROM lessons WHERE student_id = ? "
            f"AND agent IN ({placeholders}) AND status != 'skipped' "
            f"AND substr(json_extract(metadata, '$.student_done_on'), 1, 10) = ?",
            (student_id, *self._REVIEWABLE_AGENTS, day),
        ).fetchone()
        n = int(row["n"]) if row else 0

        core_subjects = tuple(sorted(config.CORE_ACADEMIC_SUBJECTS))
        subj_placeholders = ",".join("?" for _ in core_subjects)
        khan_row = self.conn.execute(
            f"SELECT COUNT(*) AS n FROM lessons WHERE student_id = ? AND agent = 'khan' "
            f"AND status != 'skipped' AND subject IN ({subj_placeholders}) "
            f"AND substr(json_extract(metadata, '$.student_done_on'), 1, 10) = ?",
            (student_id, *core_subjects, day),
        ).fetchone()
        return n + (int(khan_row["n"]) if khan_row else 0)

    def enrichment_done_on(self, student_id: int, day: str) -> int:
        """How many enrichment blocks he finished on `day` -- life skills, coding
        modules, big-project steps, trips, free-reading sessions, and (once they
        exist) art/music and movement activities. The 'a real day is more than
        academics' half of the daily-pacing count. Each finished item counts once."""
        n = 0
        for table in ("life_skills", "coding_modules"):
            row = self.conn.execute(
                f"SELECT COUNT(*) AS n FROM {table} WHERE student_id = ? "
                f"AND substr(completed_on, 1, 10) = ?",
                (student_id, day),
            ).fetchone()
            n += int(row["n"]) if row else 0
        # Project steps hang off big_projects for their student_id.
        row = self.conn.execute(
            "SELECT COUNT(*) AS n FROM project_steps ps "
            "JOIN big_projects bp ON bp.id = ps.project_id "
            "WHERE bp.student_id = ? AND substr(ps.completed_on, 1, 10) = ?",
            (student_id, day),
        ).fetchone()
        n += int(row["n"]) if row else 0
        # Trips completed that day, and free-reading sessions logged that day.
        row = self.conn.execute(
            "SELECT COUNT(*) AS n FROM travel_entries WHERE student_id = ? "
            "AND status = 'completed' AND substr(visited_on, 1, 10) = ?",
            (student_id, day),
        ).fetchone()
        n += int(row["n"]) if row else 0
        # Free reading, and the light art/music + movement enrichment activities
        # -- each logs an activity under its own source when he marks it done.
        row = self.conn.execute(
            "SELECT COUNT(*) AS n FROM activities WHERE student_id = ? "
            "AND source IN ('free_reading', 'art_music', 'movement') "
            "AND substr(occurred_on, 1, 10) = ?",
            (student_id, day),
        ).fetchone()
        n += int(row["n"]) if row else 0
        # Khan cards in a non-core subject (health, art & music, ...) are the
        # enrichment half of Khan work -- counted by his own done signal, the
        # mirror of core_lessons_done_on's Khan clause, so every Khan card moves
        # the daily count one way or the other.
        core_subjects = tuple(sorted(config.CORE_ACADEMIC_SUBJECTS))
        subj_placeholders = ",".join("?" for _ in core_subjects)
        row = self.conn.execute(
            f"SELECT COUNT(*) AS n FROM lessons WHERE student_id = ? AND agent = 'khan' "
            f"AND status != 'skipped' "
            f"AND (subject IS NULL OR subject NOT IN ({subj_placeholders})) "
            f"AND substr(json_extract(metadata, '$.student_done_on'), 1, 10) = ?",
            (student_id, *core_subjects, day),
        ).fetchone()
        n += int(row["n"]) if row else 0
        return n

    def list_rewind_reviews(
        self, student_id: int, include_completed: bool = True
    ) -> list[dict[str, Any]]:
        """Rewind reviews generated for this student, newest first. With
        `include_completed=False`, only the ones he hasn't finished yet -- what
        Home surfaces as 'ready for you'."""
        sql = "SELECT * FROM lessons WHERE student_id = ? AND agent = 'rewind'"
        if not include_completed:
            sql += " AND status != 'completed'"
        sql += " ORDER BY created_at DESC, id DESC"
        rows = _rows(self.conn.execute(sql, (student_id,)))
        for row in rows:
            row["payload"] = json.loads(row["payload"])
            row["metadata"] = json.loads(row["metadata"])
        return rows

    def set_lesson_status(self, lesson_id: int, status: str) -> None:
        if status not in ("planned", "submitted", "needs_revision", "completed", "skipped"):
            raise ValueError(f"invalid lesson status: {status}")
        self.conn.execute("UPDATE lessons SET status = ? WHERE id = ?", (status, lesson_id))
        self.conn.commit()

    def delete_lesson(self, lesson_id: int) -> None:
        """For a planned lesson nobody wants -- an accidental double-generate,
        say. Safe even if it was already logged: `activities.lesson_id` is
        `ON DELETE SET NULL`, so a logged activity just loses the back-link,
        not its own hours or credit."""
        self.conn.execute("DELETE FROM lessons WHERE id = ?", (lesson_id,))
        self.conn.commit()

    def reopen_lesson(self, lesson_id: int) -> int:
        """Undo an approval: take a completed lesson back to 'planned' so it can
        be done (and reassigned to a day). Deletes the hours the approval logged
        for it -- every activity tied to this lesson, whose subject-credit rows
        cascade with it -- so reopening never leaves phantom time on the record,
        and clears the 'done'/quiz/Khan-score signals so it reads as a fresh
        card. Does NOT set a day; the caller reschedules. Reported: a Khan card
        'accidentally approved' that 'still need[s] to be done.' Returns how many
        logged activities were removed."""
        cur = self.conn.execute(
            "DELETE FROM activities WHERE lesson_id = ?", (lesson_id,)
        )
        removed = int(cur.rowcount or 0)
        self.conn.execute(
            "UPDATE lessons SET status = 'planned', "
            "metadata = json_remove(metadata, '$.student_done_on', "
            "'$.quiz_result', '$.khan_result') "
            "WHERE id = ?",
            (lesson_id,),
        )
        self.conn.commit()
        return removed

    # -- messages (the parent <-> student chat thread) ------------------------

    _MESSAGE_SENDERS = ("parent", "student")

    def send_message(
        self,
        student_id: int,
        sender: str,
        body: str,
        lesson_id: int | None = None,
        activity_index: int | None = None,
    ) -> None:
        """Add one message to the student's thread. `sender` is 'parent' or
        'student'; a blank body is ignored. `lesson_id` (and, within it,
        `activity_index`) optionally tag the message to a specific lesson or
        activity, so it can render a 'Re: <lesson> · Activity N' jump."""
        body = (body or "").strip()
        if not body or sender not in self._MESSAGE_SENDERS:
            return
        self.conn.execute(
            "INSERT INTO messages (student_id, sender, body, lesson_id, activity_index) "
            "VALUES (?, ?, ?, ?, ?)",
            (student_id, sender, body, lesson_id, activity_index),
        )
        self.conn.commit()

    def list_messages(self, student_id: int, limit: int = 100) -> list[dict[str, Any]]:
        """The thread, oldest message first -- the last `limit` messages."""
        rows = _rows(
            self.conn.execute(
                "SELECT * FROM messages WHERE student_id = ? ORDER BY id DESC LIMIT ?",
                (student_id, limit),
            )
        )
        return list(reversed(rows))

    def unread_message_count(self, student_id: int, recipient: str) -> int:
        """How many messages `recipient` ('parent' or 'student') hasn't read --
        i.e. messages the *other* side sent that have no read stamp yet."""
        other = "student" if recipient == "parent" else "parent"
        row = _row(
            self.conn.execute(
                "SELECT COUNT(*) AS n FROM messages "
                "WHERE student_id = ? AND sender = ? AND read_at IS NULL",
                (student_id, other),
            )
        )
        return int(row["n"]) if row else 0

    def mark_messages_read(self, student_id: int, recipient: str) -> None:
        """Stamp every message `recipient` hasn't read yet as read now, so the
        sender gets a read receipt and the unread badge clears."""
        other = "student" if recipient == "parent" else "parent"
        self.conn.execute(
            "UPDATE messages SET read_at = ? "
            "WHERE student_id = ? AND sender = ? AND read_at IS NULL",
            (datetime.now().isoformat(timespec="seconds"), student_id, other),
        )
        self.conn.commit()

    def reschedule_lesson(self, lesson_id: int, new_planned_for: str) -> None:
        """Moves an already-generated, still-`planned` lesson to a new day --
        the release valve for Activity Log's Backlog section (see
        `compass.weekly.is_backlogged`/`due_lessons`). Content and status
        are untouched; only the two date fields that decide where a lesson
        lives move, so nothing about it gets regenerated or re-paid-for.

        Also reassigns `week_start` to the new date's own Monday, not just
        `planned_for` -- without that, the lesson would still look "this
        week's" to its *old* week while being invisible to the *new* week's
        own "already covered" check, so the subject's week board could show
        it under a stale week. It also needs the right `week_start` to be
        found by Math's shared-skill continuation, which reads off whatever's
        already planned for the *target* week.

        Also clears `held_back` (see `send_to_backlog`) -- a lesson that
        got to the backlog by a parent's own click leaves it the exact same
        way an automatically-backlogged one does: getting moved to a new
        day, full stop, regardless of which path put it there.

        `week_start` is computed inline here rather than via
        `compass.weekly.week_start` -- that module imports
        `compass.agents.framework`, which imports this one, so importing it
        here would be a real cycle, not just an unused one.
        """
        lesson = self.get_lesson(lesson_id)
        if lesson is None:
            return
        new_date = date.fromisoformat(new_planned_for)
        new_week_start = new_date - timedelta(days=new_date.weekday())
        metadata = lesson["metadata"]
        metadata["planned_for"] = new_planned_for
        metadata["week_start"] = new_week_start.isoformat()
        metadata.pop("held_back", None)
        self.conn.execute(
            "UPDATE lessons SET metadata = ? WHERE id = ?", (json.dumps(metadata), lesson_id)
        )
        self.conn.commit()

    def send_to_backlog(self, lesson_id: int) -> None:
        """A parent's own "not this week" call on any still-open lesson,
        any day -- the manual counterpart to `compass.weekly.is_backlogged`'s
        automatic "its whole week already ended" check. Freedom to move a
        story into the backlog on purpose, whenever a parent decides, not
        only once it's quietly run out the clock on its own.

        Sets the same `held_back` flag `is_backlogged`/`due_lessons`
        already treat identically to a naturally-elapsed week, so it takes
        effect the instant this returns: out of Landon's own view, into
        Activity Log's Backlog section, same as always.
        """
        lesson = self.get_lesson(lesson_id)
        if lesson is None:
            return
        metadata = lesson["metadata"]
        metadata["held_back"] = True
        self.conn.execute(
            "UPDATE lessons SET metadata = ? WHERE id = ?", (json.dumps(metadata), lesson_id)
        )
        self.conn.commit()

    def unhold_lesson(self, lesson_id: int) -> None:
        """Takes a lesson back out of the backlog *without* touching its
        scheduled day -- the counterpart to `send_to_backlog`, and the
        one this move control actually needs for its "Send to backlog"
        checkbox's un-checked state.

        `reschedule_lesson(lid, date.today())` is the wrong tool for that:
        a parent who's just picked a real day for a lesson in the same
        popover, then also un-checks "Send to backlog" (its own checkbox
        still reads checked until the date-pick's own rerun settles, so
        this reads as a natural next step, not a redundant one) had that
        second click silently overwrite the day they just chose back to
        today -- and today is a weekend more often than not, a day
        `board_for_week` never renders at all, so the lesson vanished
        from every view: not backlogged (today's week isn't overdue),
        not on any of the five weekday columns either. Reported directly:
        "i moved two math lessons from backlog to their own dates... and
        they have disappeared."

        This only clears `held_back`, leaving `planned_for`/`week_start`
        exactly as they already are -- whatever day a parent already
        chose (or the lesson's original day, if they never touched it at
        all) stays put.
        """
        lesson = self.get_lesson(lesson_id)
        if lesson is None:
            return
        metadata = lesson["metadata"]
        metadata.pop("held_back", None)
        self.conn.execute(
            "UPDATE lessons SET metadata = ? WHERE id = ?", (json.dumps(metadata), lesson_id)
        )
        self.conn.commit()

    def set_activity_collapsed(
        self, lesson_id: int, activity_index: int, collapsed: bool
    ) -> None:
        """Whether he's tucked one activity's card away as done -- a
        personal reading-comfort toggle, not a completion record. Nothing
        else in the app reads this (see _comic_progress_dots_html's own
        docstring on why a per-activity "done" signal isn't trustworthy
        enough to drive anything besides what he sees on his own screen).
        Persisted so a lesson worked across two sittings doesn't reopen
        every card he already collapsed.
        """
        with self._lock:
            lesson = self.get_lesson(lesson_id)
            metadata = lesson["metadata"] if lesson else {}
            indices = set(metadata.get("collapsed_activities") or [])
            if collapsed:
                indices.add(activity_index)
            else:
                indices.discard(activity_index)
            metadata["collapsed_activities"] = sorted(indices)
            self.conn.execute(
                "UPDATE lessons SET metadata = ? WHERE id = ?", (json.dumps(metadata), lesson_id)
            )
            self.conn.commit()

    def mark_student_done(self, lesson_id: int) -> None:
        """The student's own "did work today" signal.

        Feeds `active_days` (the streak) and the daily checklist/progress
        dots -- it stays true the moment he finishes his part, whether or
        not a parent has gotten to reviewing it yet. `submit_lesson` below
        calls this too, but the two stay separate methods: this one alone
        is what a handful of read-only "did he do something today" call
        sites need, without pulling in the review-gate status change.
        """
        self.conn.execute(
            "UPDATE lessons SET metadata = json_set(metadata, '$.student_done_on', ?) "
            "WHERE id = ?",
            (date.today().isoformat(), lesson_id),
        )
        self.conn.commit()

    def submit_lesson(self, lesson_id: int) -> None:
        """He's turned the whole lesson in. The gate that decides whether
        the next lesson for this subject can appear at all -- nothing
        shows in his current-lesson slot again until a parent resolves
        this one (see ui.student_lesson_view).

        Always stamps `student_done_on` too, in the same call: the streak
        and the checklist read that whether or not review has happened
        yet, and the two must never be able to drift out of sync.
        """
        self.mark_student_done(lesson_id)
        self.set_lesson_status(lesson_id, "submitted")

    def send_lesson_back(self, lesson_id: int, feedback: str = "") -> None:
        """The parent's "not yet" on the whole lesson -- reopens it as his
        current lesson again with `feedback` shown up top (see
        student_lesson_view), same shape as a bounced writing response but
        for the lesson as a whole. Passing an empty `feedback` is normal
        when a per-activity writing bounce is what triggered this: that
        activity already carries its own specific feedback inline, so
        there's nothing generic worth repeating at the lesson level.

        `lesson_feedback_history` keeps every note ever given, oldest
        first, same reasoning as set_writing_review's own history: a
        second bounce shouldn't erase the first note just because he
        hasn't fixed that part yet either.
        """
        with self._lock:
            lesson = self.get_lesson(lesson_id)
            metadata = lesson["metadata"] if lesson else {}
            if feedback:
                history = list(metadata.get("lesson_feedback_history") or [])
                history.append(feedback)
                metadata["lesson_feedback_history"] = history
                metadata["lesson_feedback"] = feedback
            # Date every bounce (feedback or not), so the weekly XP strip can
            # dock the redo on the day it actually happened. Kept separate from
            # `lesson_feedback_history` -- that's the note trail (only lesson-
            # level notes), this is the timeline of every send-back.
            stamps = list(metadata.get("sent_back_on") or [])
            stamps.append(date.today().isoformat())
            metadata["sent_back_on"] = stamps
            self.conn.execute(
                "UPDATE lessons SET metadata = ?, status = 'needs_revision' WHERE id = ?",
                (json.dumps(metadata), lesson_id),
            )
            self.conn.commit()

    def record_quiz_result(
        self,
        lesson_id: int,
        student_id: int,
        correct: int,
        total: int,
        passed: bool,
        detail: list[dict[str, Any]] | None = None,
        duration_seconds: int | None = None,
    ) -> None:
        """Stash the graded score into the lesson's metadata, alongside the
        strategy metadata already stored there (skill_id, era, and so on) --
        a summary of the *latest* attempt only, which is all Home, This Week,
        and Activity Log's own "today's score" captions have ever needed.

        Also inserts a row into `quiz_attempts`, one per call, so a second
        attempt at the same lesson doesn't overwrite the first the way the
        metadata summary above does -- `detail` (question, choices,
        correct_index, his pick, explanation, one dict per question) is what
        makes "which questions were wrong on which try" answerable later,
        instead of only existing in the browser's own session state for as
        long as that browser tab stays open. `duration_seconds` is however
        long the quiz's own collapsed container was open before this
        submission -- `None` when that moment was never captured.
        """
        today = date.today().isoformat()
        self.conn.execute(
            "UPDATE lessons SET metadata = json_set(metadata, '$.quiz_result', json(?)) "
            "WHERE id = ?",
            (
                json.dumps(
                    {
                        "correct": correct,
                        "total": total,
                        "passed": passed,
                        "graded_on": today,
                    }
                ),
                lesson_id,
            ),
        )
        self.conn.execute(
            "INSERT INTO quiz_attempts "
            "(lesson_id, student_id, correct, total, passed, detail, duration_seconds, "
            "attempted_on) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                lesson_id, student_id, correct, total, int(passed),
                json.dumps(detail or []), duration_seconds, today,
            ),
        )
        # Recording a quiz is the moment we learn something new about the skill,
        # so mastery is reconciled right here -- one place, so the up- and
        # down-grade rules can never drift between call sites (they used to live
        # in the quiz UI). Only Math lessons carry a skill_id; the other subjects
        # have no mastery gate and are left untouched.
        row = self.conn.execute(
            "SELECT metadata FROM lessons WHERE id = ?", (lesson_id,)
        ).fetchone()
        skill_id = None
        if row and row["metadata"]:
            try:
                skill_id = (json.loads(row["metadata"]) or {}).get("skill_id")
            except (ValueError, TypeError):
                skill_id = None
        if skill_id:
            self._reconcile_math_mastery(student_id, skill_id, correct, total)
        self.conn.commit()
        # Credit a small block of assessment time the first time he sits the
        # quiz -- separate from the lesson's own logged hours, once per lesson so
        # a retake never stacks.
        self._log_quiz_hours(lesson_id, student_id, today)

    def _log_quiz_hours(self, lesson_id: int, student_id: int, occurred_on: str) -> None:
        row = _row(self.conn.execute(
            "SELECT title, subject, agent, metadata FROM lessons WHERE id = ?", (lesson_id,)
        ))
        if row is None:
            return
        title = f"{row['title']} — quiz"
        already = self.conn.execute(
            "SELECT 1 FROM activities WHERE student_id = ? AND source = 'quiz' "
            "AND title = ? LIMIT 1",
            (student_id, title),
        ).fetchone()
        if already:
            return

        # A Rewind review's sit-time is a bigger, cross-subject block: credit it
        # split across the real subjects it covered (never the placeholder
        # "review" subject on the lesson row), so the hours land where the work
        # actually was. Everything else is a single-subject lesson quiz.
        if row["agent"] == "rewind":
            try:
                meta = json.loads(row["metadata"] or "{}")
            except (ValueError, TypeError):
                meta = {}
            credit_subjects = [
                s for s in (meta.get("credit_subjects") or []) if subjects.is_valid(s)
            ]
            minutes = config.REWIND_DEFAULT_MINUTES
            if credit_subjects:
                per = minutes // len(credit_subjects)
                subject_credits = {s: per for s in credit_subjects}
                # Hand any rounding remainder to the first subject so the split
                # still sums to the full block.
                subject_credits[credit_subjects[0]] += minutes - per * len(credit_subjects)
                primary = credit_subjects[0]
            else:
                primary = "reading"
                subject_credits = {primary: minutes}
            self.log_activity(
                student_id=student_id,
                title=title,
                tier=config.TIER_CORE,
                primary_subject=primary,
                minutes=minutes,
                subject_credits=subject_credits,
                occurred_on=occurred_on,
                description="Cumulative review assessment.",
                source="quiz",
            )
            return

        subject = row["subject"] or "reading"
        self.log_activity(
            student_id=student_id,
            title=title,
            tier=config.TIER_CORE,
            primary_subject=subject,
            minutes=config.QUIZ_DEFAULT_MINUTES,
            subject_credits={subject: config.QUIZ_DEFAULT_MINUTES},
            occurred_on=occurred_on,
            description="Quiz assessment.",
            source="quiz",
        )

    def _backfill_quiz_credits(self) -> None:
        """One-time credit for quizzes taken before assessment time was logged --
        once per lesson (guarded in `_log_quiz_hours`), dated to the first
        attempt. Same idempotent top-up pattern the other credit backfills use."""
        rows = self.conn.execute(
            "SELECT lesson_id, student_id, MIN(attempted_on) AS first_on "
            "FROM quiz_attempts GROUP BY lesson_id, student_id"
        ).fetchall()
        for row in rows:
            self._log_quiz_hours(
                row["lesson_id"], row["student_id"], row["first_on"] or date.today().isoformat()
            )

    def _reconcile_math_mastery(
        self, student_id: int, skill_id: str, correct: int, total: int
    ) -> None:
        """Bring one Math skill's mastery into line with a just-recorded quiz --
        the single source of truth for the automatic up- and down-grades:

          * score >= `math_mastery_percent`            -> mastered
          * score <  `quiz_pass_percent` AND currently
            mastered                                   -> back to in_progress
          * anything in between                        -> left exactly as it was

        The middle rule is the point of the rework, reported directly: a bomb
        on a skill he'd mastered undoes the mastery ("should no longer be
        mastered if he bombs a quiz"), while a solid-but-imperfect pass neither
        newly masters nor un-masters. It never invents a 'mastered' from a
        failing score, which is how a stale 80% used to linger."""
        if not total:
            return
        percent = 100 * correct / total
        mastery_bar = self.get_int_setting("math_mastery_percent")
        pass_bar = self.get_int_setting("quiz_pass_percent")
        current = self.mastery_map(student_id).get(skill_id, {})
        if percent >= mastery_bar:
            self.set_mastery(
                student_id, skill_id, "mastered", score=percent,
                notes="Auto-graded from the in-app quiz.",
            )
        elif percent < pass_bar and current.get("status") == "mastered":
            self.set_mastery(
                student_id, skill_id, "in_progress", score=percent,
                notes=f"Dropped from mastered — scored {round(percent)}% on a later quiz.",
            )

    def list_quiz_attempts(
        self, student_id: int, *, lesson_id: int | None = None, limit: int = 500
    ) -> list[dict[str, Any]]:
        """Every graded quiz attempt, newest first, joined with enough of its
        lesson to display without a second query -- the raw material for
        pages/16_Quizzes.py's attempts-over-time view. `lesson_id` narrows to
        one lesson's own history; omitted, this is every attempt he's ever
        made across every subject.
        """
        sql = (
            "SELECT qa.*, l.title AS lesson_title, l.agent AS agent, "
            "l.subject AS subject, l.topic AS topic "
            "FROM quiz_attempts qa JOIN lessons l ON l.id = qa.lesson_id "
            "WHERE qa.student_id = ?"
        )
        params: list[Any] = [student_id]
        if lesson_id is not None:
            sql += " AND qa.lesson_id = ?"
            params.append(lesson_id)
        sql += " ORDER BY qa.created_at DESC, qa.id DESC LIMIT ?"
        params.append(limit)
        rows = _rows(self.conn.execute(sql, params))
        for row in rows:
            row["passed"] = bool(row["passed"])
            row["detail"] = json.loads(row["detail"])
        return rows

    def save_writing_response(self, lesson_id: int, activity_index: int, text: str) -> None:
        """His typed response to one lesson's writing activity, keyed by that
        activity's position in the lesson -- activities have no other stable
        id, the same indexing the quiz's own per-question detail already
        uses. Read-modify-write rather than a single `json_set` call: the
        target key is a *string* index inside a nested object, a path
        `json_set` can't build from a bound parameter, only a literal.

        Also appends to `writing_response_versions` -- every save is kept,
        not just this current one, the same "never overwrite, keep every
        attempt" choice `quiz_attempts` already made. The metadata value
        above stays the fast path every reader (render_lesson's read-back,
        render_assessment_card) already uses; the version table is purely
        additive, for whoever wants the history.
        """
        with self._lock:
            lesson = self.get_lesson(lesson_id)
            metadata = lesson["metadata"] if lesson else {}
            responses = metadata.get("writing_responses") or {}
            responses[str(activity_index)] = text
            metadata["writing_responses"] = responses
            self.conn.execute(
                "UPDATE lessons SET metadata = ? WHERE id = ?", (json.dumps(metadata), lesson_id)
            )
            self.conn.execute(
                "INSERT INTO writing_response_versions "
                "(lesson_id, activity_index, student_id, text) VALUES (?, ?, ?, ?)",
                (lesson_id, activity_index, lesson["student_id"], text),
            )
            self.conn.commit()

    def set_activity_checklist_items(
        self, lesson_id: int, activity_index: int, items: list[str]
    ) -> None:
        """Backfill or edit the `checklist` parts on one activity of an
        already-generated lesson -- the parent's way to add the self-check
        gate to lessons made before checklists existed, without regenerating
        them. Edits the stored *payload* (the lesson content), not metadata,
        since that's where an activity's own fields live. Clearing the tick
        state too, so an edited list starts fresh rather than carrying stale
        ✓s from a since-removed item."""
        with self._lock:
            lesson = self.get_lesson(lesson_id)
            if lesson is None:
                return
            payload = lesson["payload"]
            activities = payload.get("activities") or []
            if activity_index < len(activities):
                activities[activity_index]["checklist"] = list(items)
            metadata = lesson["metadata"]
            state = metadata.get("checklist_checked") or {}
            state.pop(str(activity_index), None)
            metadata["checklist_checked"] = state
            self.conn.execute(
                "UPDATE lessons SET payload = ?, metadata = ? WHERE id = ?",
                (json.dumps(payload), json.dumps(metadata), lesson_id),
            )
            self.conn.commit()

    def add_lesson_resource(
        self, lesson_id: int, label: str, url: str = "", note: str = "",
        minutes: int | None = None,
    ) -> None:
        """Attach a parent-added resource to a lesson -- a link (a video, an
        article) or a plain note. Stored in the lesson's metadata under
        `parent_resources` (a list of {label, url, note, minutes}), so it rides
        alongside the AI-generated payload without touching it and shows in the
        lesson for him. `minutes` is what it credits when he marks it done. A row
        with nothing in any field is ignored."""
        label, url, note = label.strip(), url.strip(), note.strip()
        if not (label or url or note):
            return
        try:
            minutes = int(minutes) if minutes else config.RESOURCE_DEFAULT_MINUTES
        except (TypeError, ValueError):
            minutes = config.RESOURCE_DEFAULT_MINUTES
        with self._lock:
            lesson = self.get_lesson(lesson_id)
            if lesson is None:
                return
            metadata = lesson["metadata"]
            resources = metadata.get("parent_resources") or []
            resources.append(
                {"label": label, "url": url, "note": note, "minutes": max(5, minutes)}
            )
            metadata["parent_resources"] = resources
            self.conn.execute(
                "UPDATE lessons SET metadata = ? WHERE id = ?",
                (json.dumps(metadata), lesson_id),
            )
            self.conn.commit()

    def remove_lesson_resource(self, lesson_id: int, index: int) -> None:
        """Drop one parent-added resource by its position in the list -- and its
        logged time, if he'd already marked it done."""
        with self._lock:
            lesson = self.get_lesson(lesson_id)
            if lesson is None:
                return
            metadata = lesson["metadata"]
            resources = metadata.get("parent_resources") or []
            if 0 <= index < len(resources):
                activity_id = resources[index].get("activity_id")
                if activity_id:
                    self.conn.execute(
                        "DELETE FROM activities WHERE id = ?", (activity_id,)
                    )
                resources.pop(index)
                metadata["parent_resources"] = resources
                self.conn.execute(
                    "UPDATE lessons SET metadata = ? WHERE id = ?",
                    (json.dumps(metadata), lesson_id),
                )
                self.conn.commit()

    def complete_lesson_resource(
        self, lesson_id: int, index: int, student_id: int
    ) -> None:
        """He watched/read a parent resource: mark it done and log its minutes as
        instructional time (credited to the lesson's subject). Guarded so a
        second tap doesn't double-log. Stores the activity id on the resource so
        undo (and removal) can take the time back."""
        with self._lock:
            lesson = self.get_lesson(lesson_id)
            if lesson is None:
                return
            metadata = lesson["metadata"]
            resources = metadata.get("parent_resources") or []
            if not (0 <= index < len(resources)):
                return
            resource = resources[index]
            if resource.get("completed_on"):
                return
            minutes = int(resource.get("minutes") or config.RESOURCE_DEFAULT_MINUTES)
            subject = lesson.get("subject") or "reading"
            label = resource.get("label") or resource.get("url") or "Resource"
            activity_id = self.log_activity(
                student_id=student_id,
                title=f"Resource — {label}",
                tier=config.TIER_CORE,
                primary_subject=subject,
                minutes=minutes,
                subject_credits={subject: minutes},
                occurred_on=date.today().isoformat(),
                description=f"Parent resource for '{lesson.get('title', '')}'.",
                source="resource",
            )
            resource["completed_on"] = date.today().isoformat()
            resource["activity_id"] = activity_id
            metadata["parent_resources"] = resources
            self.conn.execute(
                "UPDATE lessons SET metadata = ? WHERE id = ?",
                (json.dumps(metadata), lesson_id),
            )
            self.conn.commit()

    def uncomplete_lesson_resource(self, lesson_id: int, index: int) -> None:
        """Undo 'marked done' on a resource -- clears the flag and deletes the
        instructional time it logged."""
        with self._lock:
            lesson = self.get_lesson(lesson_id)
            if lesson is None:
                return
            metadata = lesson["metadata"]
            resources = metadata.get("parent_resources") or []
            if not (0 <= index < len(resources)):
                return
            activity_id = resources[index].get("activity_id")
            if activity_id:
                self.conn.execute("DELETE FROM activities WHERE id = ?", (activity_id,))
            resources[index].pop("completed_on", None)
            resources[index].pop("activity_id", None)
            metadata["parent_resources"] = resources
            self.conn.execute(
                "UPDATE lessons SET metadata = ? WHERE id = ?",
                (json.dumps(metadata), lesson_id),
            )
            self.conn.commit()

    def set_activity_checklist(
        self, lesson_id: int, activity_index: int, checked: list[bool]
    ) -> None:
        """Which of one activity's `checklist` parts he's ticked off, current
        state only -- the whole list is rewritten each time, same
        read-modify-write on a string-keyed nested object as
        save_writing_response. The submit gate reads this back: he can't turn
        the activity in until every part is ticked."""
        with self._lock:
            lesson = self.get_lesson(lesson_id)
            metadata = lesson["metadata"] if lesson else {}
            state = metadata.get("checklist_checked") or {}
            state[str(activity_index)] = list(checked)
            metadata["checklist_checked"] = state
            self.conn.execute(
                "UPDATE lessons SET metadata = ? WHERE id = ?", (json.dumps(metadata), lesson_id)
            )
            self.conn.commit()

    def list_writing_response_versions(
        self, lesson_id: int, activity_index: int
    ) -> list[dict[str, Any]]:
        """Every saved version of one activity's response, oldest first --
        reads as a timeline of drafts rather than newest-first like
        `list_quiz_attempts`, since there's no "latest attempt matters most"
        framing here, just watching a response develop over successive
        saves.
        """
        return _rows(
            self.conn.execute(
                "SELECT * FROM writing_response_versions "
                "WHERE lesson_id = ? AND activity_index = ? ORDER BY id",
                (lesson_id, activity_index),
            )
        )

    def save_reading_check(
        self, lesson_id: int, activity_index: int, correct: int, total: int
    ) -> None:
        """His score on one activity's "did you actually read it" check.

        Stored per activity index, current value only -- this is evidence
        about one sitting, not a history worth trending. Deliberately does
        not gate anything: a reading check exists to tell a parent whether
        the reading happened, and locking a lesson behind one would strand
        him on a book he genuinely did read if a question came out wrong.
        """
        with self._lock:
            lesson = self.get_lesson(lesson_id)
            metadata = lesson["metadata"] if lesson else {}
            results = metadata.get("reading_checks") or {}
            results[str(activity_index)] = {
                "correct": correct,
                "total": total,
                "checked_on": date.today().isoformat(),
            }
            metadata["reading_checks"] = results
            self.conn.execute(
                "UPDATE lessons SET metadata = ? WHERE id = ?", (json.dumps(metadata), lesson_id)
            )
            self.conn.commit()

    def save_writing_ai_review(
        self, lesson_id: int, activity_index: int, review: dict[str, Any]
    ) -> None:
        """The automated read of one writing response (see
        compass/agents/writing_review.py), stored per activity index.

        Written once and never regenerated -- the "one call per activity"
        rule that keeps a student from iterating against the reviewer
        instead of thinking lives on the read side (`existing_review` gates
        the button), but nothing here overwrites either.
        """
        with self._lock:
            lesson = self.get_lesson(lesson_id)
            metadata = lesson["metadata"] if lesson else {}
            reviews = metadata.get("writing_ai_review") or {}
            reviews[str(activity_index)] = review
            metadata["writing_ai_review"] = reviews
            self.conn.execute(
                "UPDATE lessons SET metadata = ? WHERE id = ?", (json.dumps(metadata), lesson_id)
            )
            self.conn.commit()

    def set_writing_review(
        self,
        lesson_id: int,
        activity_index: int,
        status: str,
        feedback: str = "",
        approval_note: str = "",
    ) -> None:
        """Where one writing response sits in the draft -> submitted ->
        parent-decision loop: 'draft' (his to edit, the default before
        anything is recorded), 'submitted' (passed the automated checks,
        waiting on a parent), 'needs_revision' (a parent sent it back,
        with `feedback`), or 'approved' (a parent signed off). Current
        status only, same "fast path lives in metadata" choice as
        quiz_result/assessment_result -- the response text's own full
        history already lives in writing_response_versions.

        `feedback_history` keeps every note a parent has ever given on this
        one activity, oldest first. A second bounce used to silently
        overwrite the first note in `feedback` -- if he'd fixed the first
        thing but not the second, the note explaining the first was
        already gone by the time he went looking for it. `feedback` still
        holds just the latest on its own, for anything that only ever
        needed "what did they just say."

        `approval_note` is the other half of the loop: a parent can accept a
        piece *and* leave a note he still has to read -- praise, or a "next
        time, do X" that isn't worth another round of revision. It's stored
        as `approval_feedback` with `approval_read_at = None`, and his view
        holds an acknowledgement gate until he marks it read (see
        `mark_writing_feedback_read`), mirroring the travel-journal
        read-receipt. Only meaningful when approving.
        """
        if status not in config.WRITING_REVIEW_STATUSES:
            raise ValueError(f"invalid writing review status: {status}")
        with self._lock:
            lesson = self.get_lesson(lesson_id)
            metadata = lesson["metadata"] if lesson else {}
            reviews = metadata.get("writing_review") or {}
            history = list(
                (reviews.get(str(activity_index)) or {}).get("feedback_history") or []
            )
            if feedback:
                history.append(feedback)
            entry = {
                "status": status,
                "feedback": feedback,
                "feedback_history": history,
            }
            if status == config.WRITING_APPROVED and approval_note:
                entry["approval_feedback"] = approval_note
                entry["approval_read_at"] = None
            # His reply to a send-back rides through to SUBMITTED so a parent
            # sees, next to the reworked piece, what he said he'd change. A
            # fresh bounce (NEEDS_REVISION) or a reopen (DRAFT) clears it --
            # that reply was about the previous note.
            if status == config.WRITING_SUBMITTED:
                prior_reply = (reviews.get(str(activity_index)) or {}).get("revision_reply")
                if prior_reply:
                    entry["revision_reply"] = prior_reply
            reviews[str(activity_index)] = entry
            metadata["writing_review"] = reviews
            self.conn.execute(
                "UPDATE lessons SET metadata = ? WHERE id = ?", (json.dumps(metadata), lesson_id)
            )
            self.conn.commit()

    def mark_writing_feedback_read(
        self, lesson_id: int, activity_index: int, reply: str
    ) -> None:
        """Clear an approval note -- but on the same terms the travel
        read-receipt uses, not a bare tap. `reply` is his own words on
        something specific in the note (min-word count enforced by the caller,
        the "downgrade, don't block" pattern from
        config.WRITING_FEEDBACK_REPLY_MIN_WORDS), stored as `approval_reply`
        next to the read stamp so a parent has something real to read rather
        than a timestamp (reported: "require him to do more than just i read
        it"). No-op if there's nothing to acknowledge."""
        with self._lock:
            lesson = self.get_lesson(lesson_id)
            metadata = lesson["metadata"] if lesson else {}
            reviews = metadata.get("writing_review") or {}
            entry = reviews.get(str(activity_index))
            if not entry or not entry.get("approval_feedback"):
                return
            entry["approval_read_at"] = datetime.now().isoformat(timespec="seconds")
            entry["approval_reply"] = reply
            reviews[str(activity_index)] = entry
            metadata["writing_review"] = reviews
            self.conn.execute(
                "UPDATE lessons SET metadata = ? WHERE id = ?", (json.dumps(metadata), lesson_id)
            )
            self.conn.commit()

    def set_writing_revision_reply(
        self, lesson_id: int, activity_index: int, reply: str
    ) -> None:
        """His reply to a send-back, stored as `revision_reply` on the piece so
        turning a redo back in takes a few real words about what he's changing,
        not a silent resubmit (the same gate approval notes carry). Kept when he
        resubmits so a parent sees it beside the reworked piece; cleared by a
        fresh bounce. No-op if the piece isn't sent back."""
        with self._lock:
            lesson = self.get_lesson(lesson_id)
            metadata = lesson["metadata"] if lesson else {}
            reviews = metadata.get("writing_review") or {}
            entry = reviews.get(str(activity_index))
            if not entry or entry.get("status") != config.WRITING_NEEDS_REVISION:
                return
            entry["revision_reply"] = reply
            reviews[str(activity_index)] = entry
            metadata["writing_review"] = reviews
            self.conn.execute(
                "UPDATE lessons SET metadata = ? WHERE id = ?", (json.dumps(metadata), lesson_id)
            )
            self.conn.commit()

    def unread_writing_feedback(self, student_id: int) -> list[dict[str, Any]]:
        """Approval notes on writing he hasn't ticked off yet -- the thing
        Home surfaces so a note on an *approved* piece isn't lost the moment
        the lesson leaves his active view (approved -> completed drops it off
        every subject page). One entry per unread note, newest lesson first:
        each carries the lesson id, activity index, the activity's title and
        the note itself, everything Home needs to show it and clear it inline
        without a round trip to a page a completed lesson no longer appears on.

        The writing_review map lives in each lesson's metadata JSON, so this
        scans rather than filtering in SQL -- there are only ever a handful of
        lessons in flight per student, and the alternative is a second table
        duplicating state that already has one home."""
        out: list[dict[str, Any]] = []
        rows = _rows(
            self.conn.execute(
                "SELECT id, topic, title, payload, metadata FROM lessons WHERE student_id = ? "
                "ORDER BY id DESC",
                (student_id,),
            )
        )
        for row in rows:
            metadata = json.loads(row["metadata"])
            reviews = metadata.get("writing_review") or {}
            if not reviews:
                continue
            activities = (json.loads(row["payload"]).get("activities")) or []
            for index_str, review in reviews.items():
                if review.get("approval_feedback") and not review.get("approval_read_at"):
                    try:
                        index = int(index_str)
                    except (TypeError, ValueError):
                        continue
                    activity = activities[index] if index < len(activities) else {}
                    out.append(
                        {
                            "lesson_id": row["id"],
                            "activity_index": index,
                            "activity_title": activity.get("title") or "Writing",
                            "lesson_title": row["title"] or row["topic"] or "a lesson",
                            "note": review["approval_feedback"],
                        }
                    )
        return out

    def record_assessment(self, lesson_id: int, verdict: str, notes: str = "") -> None:
        """The parent's digital check on a lesson's `assessment` block, for
        subjects with no mastery graph to hook into (Science/English/History
        -- Math's equivalent is calling `set_mastery` directly, from the same
        inline card). One current value per lesson, not a history table like
        `quiz_attempts`: there's exactly one assessment to record here, not
        repeatable attempts.
        """
        if verdict not in config.ASSESSMENT_VERDICTS:
            raise ValueError(f"invalid assessment verdict: {verdict}")
        with self._lock:
            lesson = self.get_lesson(lesson_id)
            metadata = lesson["metadata"] if lesson else {}
            metadata["assessment_result"] = {
                "verdict": verdict,
                "notes": notes,
                "assessed_on": date.today().isoformat(),
            }
            self.conn.execute(
                "UPDATE lessons SET metadata = ? WHERE id = ?", (json.dumps(metadata), lesson_id)
            )
            self.conn.commit()

    def record_activity_grade(
        self, lesson_id: int, activity_index: int, verdict: str, notes: str = ""
    ) -> None:
        """The parent's grade for ONE of a lesson's two comprehension activities,
        scored against that activity's own answer key. This is the new fixed
        lesson shape's grading: a lesson's grade is its two activity verdicts
        plus the quiz (plus math mastery), instead of the old single per-lesson
        `assessment` band. Stored per index under `activity_results`, so the two
        activities are graded and re-graded independently -- one current value
        each, not an attempt history."""
        if verdict not in config.ASSESSMENT_VERDICTS:
            raise ValueError(f"invalid assessment verdict: {verdict}")
        with self._lock:
            lesson = self.get_lesson(lesson_id)
            metadata = lesson["metadata"] if lesson else {}
            results = dict(metadata.get("activity_results") or {})
            results[str(activity_index)] = {
                "verdict": verdict,
                "notes": notes,
                "assessed_on": date.today().isoformat(),
            }
            metadata["activity_results"] = results
            self.conn.execute(
                "UPDATE lessons SET metadata = ? WHERE id = ?", (json.dumps(metadata), lesson_id)
            )
            self.conn.commit()

    # -- activities and multi-subject credits ---------------------------------

    def log_activity(
        self,
        student_id: int,
        title: str,
        tier: str,
        primary_subject: str,
        minutes: int,
        subject_credits: dict[str, int],
        occurred_on: str | None = None,
        description: str = "",
        source: str = "manual",
        location: str = "",
        lesson_id: int | None = None,
    ) -> int:
        """Log instructional time, crediting one or more of the 11 WA subjects.

        `minutes` is the real elapsed time and is what counts toward the 1,000-hour
        floor. `subject_credits` may sum to more than `minutes` — that is Tier 2
        folding working as intended.
        """
        if minutes <= 0:
            raise ValueError("minutes must be positive")
        if not subject_credits:
            subject_credits = {primary_subject: minutes}

        cur = self.conn.execute(
            "INSERT INTO activities "
            "(student_id, lesson_id, title, description, tier, primary_subject, "
            " source, minutes, occurred_on, location) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                student_id,
                lesson_id,
                title,
                description,
                tier,
                primary_subject,
                source,
                int(minutes),
                occurred_on or date.today().isoformat(),
                location,
            ),
        )
        activity_id = int(cur.lastrowid)
        for subject, credit in subject_credits.items():
            credit = int(credit)
            if credit <= 0:
                continue
            self.conn.execute(
                "INSERT INTO activity_subject_credits (activity_id, subject, minutes) "
                "VALUES (?, ?, ?) "
                "ON CONFLICT(activity_id, subject) DO UPDATE SET minutes = excluded.minutes",
                (activity_id, subject, credit),
            )
        if lesson_id is not None:
            self.set_lesson_status(lesson_id, "completed")
        self.conn.commit()
        return activity_id

    def log_free_reading(
        self, student_id: int, title: str, minutes: int, occurred_on: str | None = None
    ) -> int:
        """Credit independent free reading -- comics, novels, hobby books he
        reads on his own time. Reading is reading; this counts it toward the
        Reading hours on his own signal, no parent step. Returns the activity id."""
        clean = (title or "").strip() or "a book"
        return self.log_activity(
            student_id=student_id,
            title=f"Free reading — {clean}",
            tier=config.TIER_CORE,
            primary_subject="reading",
            minutes=int(minutes),
            subject_credits={"reading": int(minutes)},
            occurred_on=occurred_on or date.today().isoformat(),
            description="Independent free reading.",
            source="free_reading",
        )

    def list_enrichment_activities(
        self, student_id: int, track: str, include_done: bool = True
    ) -> list[dict[str, Any]]:
        """The light art/music or movement activities generated for him under
        `track`, newest first. With include_done=False, only the ones he hasn't
        finished yet -- what Home surfaces."""
        sql = "SELECT * FROM lessons WHERE student_id = ? AND agent = ?"
        if not include_done:
            sql += " AND status != 'completed'"
        sql += " ORDER BY created_at DESC, id DESC"
        rows = _rows(self.conn.execute(sql, (student_id, track)))
        for row in rows:
            row["payload"] = json.loads(row["payload"])
            row["metadata"] = json.loads(row["metadata"])
        return rows

    def save_enrichment_photo(
        self,
        lesson_id: int,
        filename: str,
        content: bytes,
        content_type: str = "image/jpeg",
    ) -> None:
        """Store (or replace) the OPTIONAL snapshot of what he made for an art
        card -- one photo per enrichment lesson, so re-uploading swaps it rather
        than piling up. The parent gallery reads it back next to his reflection."""
        self.conn.execute(
            "INSERT INTO enrichment_photos "
            "(lesson_id, filename, content_type, content) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(lesson_id) DO UPDATE SET "
            "filename = excluded.filename, content_type = excluded.content_type, "
            "content = excluded.content, uploaded_on = datetime('now')",
            (lesson_id, filename, content_type, content),
        )
        self.conn.commit()

    def get_enrichment_photo(self, lesson_id: int) -> dict[str, Any] | None:
        """The stored photo for an art card, or None when he turned it in without
        one (the common case -- the photo is always optional)."""
        return _row(
            self.conn.execute(
                "SELECT * FROM enrichment_photos WHERE lesson_id = ?", (lesson_id,)
            )
        )

    # -- saved art prompts (a parent's reusable art-card briefs) ----------------

    def save_art_prompt(self, student_id: int, name: str, body: str) -> None:
        """Store (or update) a reusable art-card prompt under `name`. Saving under
        an existing name replaces its body -- one current copy per (student, name),
        so editing and re-saving is how a prompt is revised."""
        self.conn.execute(
            "INSERT INTO art_prompts (student_id, name, body) VALUES (?, ?, ?) "
            "ON CONFLICT(student_id, name) DO UPDATE SET "
            "body = excluded.body, updated_at = datetime('now')",
            (student_id, name.strip(), body),
        )
        self.conn.commit()

    def list_art_prompts(self, student_id: int) -> list[dict[str, Any]]:
        """The parent's saved art prompts, by name."""
        return _rows(
            self.conn.execute(
                "SELECT * FROM art_prompts WHERE student_id = ? ORDER BY name COLLATE NOCASE",
                (student_id,),
            )
        )

    def delete_art_prompt(self, student_id: int, name: str) -> None:
        self.conn.execute(
            "DELETE FROM art_prompts WHERE student_id = ? AND name = ?",
            (student_id, name.strip()),
        )
        self.conn.commit()

    # -- business profile (the "start a little business" project) ---------------

    def get_business_profile(self, student_id: int) -> dict[str, Any]:
        """His stored business details, or an empty default when he hasn't set
        any up yet. Always returns a dict (never None), so callers can read
        fields straight off it."""
        from compass import business

        row = _row(
            self.conn.execute(
                "SELECT data FROM business_profile WHERE student_id = ?", (student_id,)
            )
        )
        profile = business.default_profile()
        if row and row["data"]:
            try:
                stored = json.loads(row["data"])
            except (TypeError, ValueError):
                stored = {}
            if isinstance(stored, dict):
                profile.update(stored)
        return profile

    def save_business_profile(self, student_id: int, data: dict[str, Any]) -> None:
        """Store (replace) his business profile -- one row per student."""
        self.conn.execute(
            "INSERT INTO business_profile (student_id, data) VALUES (?, ?) "
            "ON CONFLICT(student_id) DO UPDATE SET "
            "data = excluded.data, updated_at = datetime('now')",
            (student_id, json.dumps(data)),
        )
        self.conn.commit()

    # -- business jobs (the money / bookkeeping side) ---------------------------

    @staticmethod
    def _dollars(cents: int) -> float:
        return round(int(cents) / 100, 2)

    def add_business_job(
        self,
        student_id: int,
        *,
        job_date: str,
        customer: str = "",
        description: str = "",
        earned: float = 0.0,
        expense: float = 0.0,
        minutes: int = 0,
        count_math: bool = False,
        count_writing: bool = False,
    ) -> int:
        """Record one job he did. `earned`/`expense` are dollars (stored as whole
        cents). When `minutes` > 0 the labor time is logged to Occupational
        Education so the work counts as school.

        The business also teaches real Math (pricing, change, profit) and Writing
        (flyers, receipts). Those are credited as their own small, separate blocks
        -- `config.BUSINESS_BOOKKEEPING_MINUTES` to Math when `count_math`, and
        `config.BUSINESS_WRITING_MINUTES` to Writing when `count_writing` -- so the
        hours stay honest (a slice of genuine work, never the same minutes
        double-billed). All logged activities are linked to the job, so deleting
        it removes every one. Returns the job id."""
        minutes = max(0, int(minutes))
        who = (customer or "").strip()
        desc = (description or "").strip()
        activity_id: int | None = None
        if minutes > 0:
            activity_id = self.log_activity(
                student_id=student_id,
                title=f"Yard job — {who}" if who else "Yard job",
                tier=config.TIER_CORE,
                primary_subject="occupational_education",
                minutes=minutes,
                subject_credits={"occupational_education": minutes},
                occurred_on=job_date,
                description=desc,
                source="business",
            )
        math_activity_id: int | None = None
        if count_math and config.BUSINESS_BOOKKEEPING_MINUTES > 0:
            math_activity_id = self.log_activity(
                student_id=student_id,
                title=f"Business math — {who}" if who else "Business math",
                tier=config.TIER_CORE,
                primary_subject="math",
                minutes=config.BUSINESS_BOOKKEEPING_MINUTES,
                subject_credits={"math": config.BUSINESS_BOOKKEEPING_MINUTES},
                occurred_on=job_date,
                description="Priced the job and worked out the money (charged, spent, profit).",
                source="business",
            )
        writing_activity_id: int | None = None
        if count_writing and config.BUSINESS_WRITING_MINUTES > 0:
            writing_activity_id = self.log_activity(
                student_id=student_id,
                title="Business writing",
                tier=config.TIER_CORE,
                primary_subject="writing",
                minutes=config.BUSINESS_WRITING_MINUTES,
                subject_credits={"writing": config.BUSINESS_WRITING_MINUTES},
                occurred_on=job_date,
                description="Wrote a flyer, receipt, or note for the business.",
                source="business",
            )
        cur = self.conn.execute(
            "INSERT INTO business_jobs "
            "(student_id, job_date, customer, description, earned_cents, "
            " expense_cents, minutes, activity_id, math_activity_id, writing_activity_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                student_id, job_date, who, desc,
                round(float(earned) * 100), round(float(expense) * 100), minutes,
                activity_id, math_activity_id, writing_activity_id,
            ),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def list_business_jobs(self, student_id: int) -> list[dict[str, Any]]:
        """His jobs, newest first, with money as dollars (earned/expense/profit)."""
        rows = _rows(self.conn.execute(
            "SELECT * FROM business_jobs WHERE student_id = ? "
            "ORDER BY job_date DESC, id DESC",
            (student_id,),
        ))
        for row in rows:
            row["earned"] = self._dollars(row["earned_cents"])
            row["expense"] = self._dollars(row["expense_cents"])
            row["profit"] = self._dollars(row["earned_cents"] - row["expense_cents"])
        return rows

    def delete_business_job(self, job_id: int) -> None:
        """Remove a job and every block of school time it logged (the labor
        Occupational-Education hours plus any Math/Writing credit)."""
        row = _row(self.conn.execute(
            "SELECT activity_id, math_activity_id, writing_activity_id "
            "FROM business_jobs WHERE id = ?", (job_id,)
        ))
        if row:
            for col in ("activity_id", "math_activity_id", "writing_activity_id"):
                if row[col] is not None:
                    self.delete_activity(int(row[col]))
        self.conn.execute("DELETE FROM business_jobs WHERE id = ?", (job_id,))
        self.conn.commit()

    def business_subject_minutes(self, student_id: int) -> dict[str, int]:
        """How many minutes the business has credited to each subject -- the
        breakdown behind "how this counts as school". Reads the activity credits
        his jobs logged (source='business'), so it reflects Occupational
        Education labor plus any Math/Writing he counted."""
        cur = self.conn.execute(
            "SELECT asc_.subject AS subject, COALESCE(SUM(asc_.minutes), 0) AS minutes "
            "FROM activity_subject_credits asc_ "
            "JOIN activities a ON a.id = asc_.activity_id "
            "WHERE a.student_id = ? AND a.source = 'business' "
            "GROUP BY asc_.subject",
            (student_id,),
        )
        return {r["subject"]: int(r["minutes"]) for r in cur.fetchall()}

    def business_monthly_totals(self, student_id: int) -> list[dict[str, Any]]:
        """Per-month recap of his jobs -- newest month first. Each row:
        {month 'YYYY-MM', jobs, earned, expense, profit (dollars), minutes}.
        The "season summary" he can be proud of and you can keep for records."""
        cur = self.conn.execute(
            "SELECT substr(job_date, 1, 7) AS month, COUNT(*) AS jobs, "
            "COALESCE(SUM(earned_cents), 0) AS earned, "
            "COALESCE(SUM(expense_cents), 0) AS expense, "
            "COALESCE(SUM(minutes), 0) AS minutes "
            "FROM business_jobs WHERE student_id = ? "
            "GROUP BY month ORDER BY month DESC",
            (student_id,),
        )
        out: list[dict[str, Any]] = []
        for r in cur.fetchall():
            earned_c, expense_c = int(r["earned"]), int(r["expense"])
            out.append({
                "month": r["month"],
                "jobs": int(r["jobs"]),
                "earned": self._dollars(earned_c),
                "expense": self._dollars(expense_c),
                "profit": self._dollars(earned_c - expense_c),
                "minutes": int(r["minutes"]),
            })
        return out

    def business_totals(self, student_id: int) -> dict[str, Any]:
        """Running totals across all his jobs: earned, spent, profit (dollars),
        number of jobs, and total minutes worked."""
        row = _row(self.conn.execute(
            "SELECT COUNT(*) AS jobs, "
            "COALESCE(SUM(earned_cents), 0) AS earned, "
            "COALESCE(SUM(expense_cents), 0) AS expense, "
            "COALESCE(SUM(minutes), 0) AS minutes "
            "FROM business_jobs WHERE student_id = ?",
            (student_id,),
        )) or {}
        earned_c = int(row.get("earned") or 0)
        expense_c = int(row.get("expense") or 0)
        return {
            "jobs": int(row.get("jobs") or 0),
            "earned": self._dollars(earned_c),
            "expense": self._dollars(expense_c),
            "profit": self._dollars(earned_c - expense_c),
            "minutes": int(row.get("minutes") or 0),
        }

    # -- business houses (his neighborhood lead / customer map) -----------------

    _HOUSE_STATUSES = ("customer", "maybe", "avoid")

    def add_business_house(
        self, student_id: int, nickname: str = "", *,
        number: str = "", street: str = "", status: str = "maybe", notes: str = "",
    ) -> int:
        """Add a house to his neighborhood map. `number` is the house number (the
        real identifier for a customer's house); `nickname` is an optional memory
        aid. `status` is 'customer' (said yes), 'maybe' (come back), or 'avoid' (a
        not-so-friendly no); anything else is normalized to 'maybe'. Returns the
        house id."""
        status = status if status in self._HOUSE_STATUSES else "maybe"
        cur = self.conn.execute(
            "INSERT INTO business_houses (student_id, nickname, number, street, status, notes) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (student_id, nickname.strip(), number.strip(), street.strip(), status, notes.strip()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def list_business_houses(self, student_id: int) -> list[dict[str, Any]]:
        """His houses, grouped sensibly for the map: by street, then by the order
        he added them."""
        return _rows(self.conn.execute(
            "SELECT * FROM business_houses WHERE student_id = ? "
            "ORDER BY street, CAST(number AS INTEGER), number, id",
            (student_id,),
        ))

    def update_business_house(
        self, house_id: int, *,
        nickname: str | None = None, number: str | None = None,
        street: str | None = None, status: str | None = None, notes: str | None = None,
    ) -> None:
        """Partial update -- only the fields passed are changed. An unrecognized
        status is ignored rather than stored."""
        sets: list[str] = []
        params: list[Any] = []
        if nickname is not None:
            sets.append("nickname = ?"); params.append(nickname.strip())
        if number is not None:
            sets.append("number = ?"); params.append(number.strip())
        if street is not None:
            sets.append("street = ?"); params.append(street.strip())
        if status is not None and status in self._HOUSE_STATUSES:
            sets.append("status = ?"); params.append(status)
        if notes is not None:
            sets.append("notes = ?"); params.append(notes.strip())
        if not sets:
            return
        params.append(house_id)
        self.conn.execute(
            f"UPDATE business_houses SET {', '.join(sets)} WHERE id = ?", params
        )
        self.conn.commit()

    def delete_business_house(self, house_id: int) -> None:
        self.conn.execute("DELETE FROM business_houses WHERE id = ?", (house_id,))
        self.conn.commit()

    def business_house_streets(self, student_id: int) -> list[str]:
        """Distinct non-empty street names he's used -- for the 'pick a street'
        dropdown, so he doesn't retype 'Maple Street' every time."""
        cur = self.conn.execute(
            "SELECT DISTINCT street FROM business_houses "
            "WHERE student_id = ? AND street != '' ORDER BY street",
            (student_id,),
        )
        return [r["street"] for r in cur.fetchall()]

    def business_house_visit_counts(self, student_id: int) -> dict[str, int]:
        """How many logged jobs match each house (his repeat-customer view) --
        keyed by the house nickname lower-cased, matched against each job's
        customer field. A loose, forgiving match: it's a helpful count, not a
        source of truth, so a house with no matching jobs simply shows zero."""
        houses = self.list_business_houses(student_id)
        jobs = self.list_business_jobs(student_id)
        customers = [(j["customer"] or "").strip().lower() for j in jobs]
        counts: dict[str, int] = {}
        for house in houses:
            nick = (house["nickname"] or "").strip().lower()
            if not nick:
                continue
            counts[nick] = sum(1 for c in customers if c and (c == nick or nick in c or c in nick))
        return counts

    def complete_enrichment_activity(
        self, lesson_id: int, student_id: int, occurred_on: str | None = None,
        reflection: str = "",
        photo: tuple[str, bytes, str] | None = None,
    ) -> None:
        """He finished a light enrichment activity (art/music or movement): log
        its time to the WA subject it covers, mark it done, and complete it. Logs
        once per activity (guarded on the activity title+source), so re-opening it
        never stacks hours. The logged `source` (the track key) is what the daily
        enrichment count and the compliance dashboard read. `reflection` (his
        one-line 'what I made / what I'd change' on an art card) is folded into the
        logged activity's description, so it shows in the instructional record.
        `photo` -- an OPTIONAL `(filename, bytes, content_type)` snapshot of what he
        made -- is stored for the parent gallery; a card always turns in fine with
        no photo (rough is the point)."""
        lesson = self.get_lesson(lesson_id)
        if lesson is None:
            return
        if photo is not None:
            self.save_enrichment_photo(lesson_id, photo[0], photo[1], photo[2])
        meta = lesson.get("metadata") or {}
        track = meta.get("track") or lesson.get("agent") or "movement"
        subject = meta.get("credit_subject") or "health"
        if not subjects.is_valid(subject):
            subject = "health"
        spec = config.ENRICHMENT_TRACKS.get(track, {})
        minutes = int((lesson.get("payload") or {}).get("estimated_minutes") or spec.get("minutes") or 30)
        when = occurred_on or date.today().isoformat()
        title = lesson.get("title") or spec.get("label") or "Enrichment"
        already = self.conn.execute(
            "SELECT 1 FROM activities WHERE student_id = ? AND source = ? AND title = ? LIMIT 1",
            (student_id, track, title),
        ).fetchone()
        if not already:
            label = spec.get("label", "Enrichment")
            description = (
                f"{label}: {reflection.strip()}" if reflection.strip()
                else f"{label} activity."
            )
            self.log_activity(
                student_id=student_id,
                title=title,
                tier=config.TIER_CORE,
                primary_subject=subject,
                minutes=minutes,
                subject_credits={subject: minutes},
                occurred_on=when,
                description=description,
                source=track,
            )
        # Keep his one-line reflection on the lesson metadata too (not only in
        # the logged activity's description), so the parent art gallery can read
        # it straight off the lesson without matching activity rows back by title.
        if reflection.strip():
            meta["reflection"] = reflection.strip()
            self.conn.execute(
                "UPDATE lessons SET metadata = ? WHERE id = ?",
                (json.dumps(meta), lesson_id),
            )
            self.conn.commit()
        self.mark_student_done(lesson_id)
        self.set_lesson_status(lesson_id, "completed")

    def recent_free_reading(self, student_id: int, limit: int = 5) -> list[dict[str, Any]]:
        """His recent free-reading entries -- the little 'what I've read' shelf.
        Titles come back with the 'Free reading — ' prefix already stripped."""
        rows = _rows(self.conn.execute(
            "SELECT title, minutes, occurred_on FROM activities "
            "WHERE student_id = ? AND source = 'free_reading' ORDER BY id DESC LIMIT ?",
            (student_id, limit),
        ))
        for row in rows:
            row["title"] = str(row["title"]).replace("Free reading — ", "", 1)
        return rows

    def list_activities(
        self,
        student_id: int,
        start: str | None = None,
        end: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM activities WHERE student_id = ?"
        params: list[Any] = [student_id]
        if start:
            sql += " AND occurred_on >= ?"
            params.append(start)
        if end:
            sql += " AND occurred_on <= ?"
            params.append(end)
        sql += " ORDER BY occurred_on DESC, id DESC"
        if limit:
            sql += " LIMIT ?"
            params.append(limit)
        activities = _rows(self.conn.execute(sql, params))
        if not activities:
            return []
        ids = [a["id"] for a in activities]
        placeholders = ",".join("?" for _ in ids)
        credits = _rows(
            self.conn.execute(
                "SELECT * FROM activity_subject_credits "
                f"WHERE activity_id IN ({placeholders})",
                ids,
            )
        )
        by_activity: dict[int, dict[str, int]] = {}
        for credit in credits:
            by_activity.setdefault(credit["activity_id"], {})[credit["subject"]] = credit[
                "minutes"
            ]
        for activity in activities:
            activity["credits"] = by_activity.get(activity["id"], {})
        return activities

    def delete_activity(self, activity_id: int) -> None:
        self.conn.execute("DELETE FROM activities WHERE id = ?", (activity_id,))
        self.conn.commit()

    # -- Tier 3 choice topics -------------------------------------------------

    def list_choice_topics(self, student_id: int) -> list[dict[str, Any]]:
        return _rows(
            self.conn.execute(
                "SELECT * FROM choice_topics WHERE student_id = ? "
                "ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'approved' THEN 1 "
                "WHEN 'proposed' THEN 2 WHEN 'done' THEN 3 ELSE 4 END, id DESC",
                (student_id,),
            )
        )

    def choice_topics_for_week(self, student_id: int, week_start: str) -> list[dict[str, Any]]:
        """Every topic assigned inside the 5-day span starting `week_start`
        (Mon-Fri), any active/status state -- mirrors life_skills_for_week,
        the raw material for the unified weekly board. `choice_topics` has
        no `sort_order` column, unlike life_skills/coding_modules -- id is
        the tiebreaker instead."""
        week_end = (date.fromisoformat(week_start) + timedelta(days=4)).isoformat()
        return _rows(
            self.conn.execute(
                "SELECT * FROM choice_topics WHERE student_id = ? AND scheduled_for IS NOT NULL "
                "AND scheduled_for BETWEEN ? AND ? ORDER BY scheduled_for, id",
                (student_id, week_start, week_end),
            )
        )

    def add_choice_topic(
        self,
        student_id: int,
        title: str,
        description: str = "",
        category: str = "",
        credit_subject: str = "occupational_education",
        active: bool = True,
    ) -> int:
        """`active=True` by default -- unlike lessons/project_steps, this
        feature never hid anything from him before this column existed, so
        a freshly proposed topic stays exactly as visible as it always was.
        A parent parks one in the backlog explicitly (see
        `set_choice_topic_active`) if they'd rather he not see it yet."""
        cur = self.conn.execute(
            "INSERT INTO choice_topics "
            "(student_id, title, description, category, credit_subject, active) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (student_id, title, description, category, credit_subject, int(active)),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def set_choice_status(self, topic_id: int, status: str, parent_note: str = "") -> None:
        self.conn.execute(
            "UPDATE choice_topics SET status = ?, decided_on = date('now'), "
            "parent_note = CASE WHEN ? != '' THEN ? ELSE parent_note END WHERE id = ?",
            (status, parent_note, parent_note, topic_id),
        )
        self.conn.commit()

    def set_choice_topic_active(self, topic_id: int, active: bool) -> None:
        """Backlog vs visible to him -- unrelated to `status`, same as
        `set_life_skill_active`/`set_project_step_active` are unrelated to
        their own done-state. Never touches `status`, `decided_on`, or
        `parent_note` -- this is purely a visibility flag layered on top."""
        self.conn.execute(
            "UPDATE choice_topics SET active = ? WHERE id = ?", (int(active), topic_id)
        )
        self.conn.commit()

    def schedule_choice_topic(self, topic_id: int, scheduled_for: str | None) -> None:
        """Assigning a date also unlocks (`active = 1`) -- same reasoning as
        `schedule_life_skill`. Clearing the date does not re-lock it."""
        if scheduled_for:
            self.conn.execute(
                "UPDATE choice_topics SET scheduled_for = ?, active = 1 WHERE id = ?",
                (scheduled_for, topic_id),
            )
        else:
            self.conn.execute(
                "UPDATE choice_topics SET scheduled_for = ? WHERE id = ?",
                (scheduled_for, topic_id),
            )
        self.conn.commit()

    def delete_choice_topic(self, topic_id: int) -> None:
        self.conn.execute("DELETE FROM choice_topics WHERE id = ?", (topic_id,))
        self.conn.commit()

    # -- Landon's Travels ---------------------------------------------------------

    def add_travel_entry(
        self,
        student_id: int,
        state: str,
        visited_on: str,
        title: str = "",
        story: str = "",
        park_key: str | None = None,
        favorite_moment: str = "",
        would_return: str = "",
        status: str = "completed",
        requirements: str = "",
    ) -> int:
        """`status` defaults to 'completed' -- the old, zero-friction
        behavior for anything that doesn't say otherwise (every existing
        caller, including the park_visits migration). The journal page
        itself passes 'submitted' for a real written entry or 'planned' for
        a parent-assigned stub with no story yet, since only it knows
        which one this is."""
        cur = self.conn.execute(
            "INSERT INTO travel_entries "
            "(student_id, state, park_key, title, story, favorite_moment, would_return, "
            " visited_on, status, requirements) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                student_id, state, park_key, title, story, favorite_moment, would_return,
                visited_on, status, requirements,
            ),
        )
        self.conn.commit()
        return cur.lastrowid  # type: ignore[return-value]

    def list_travel_entries(self, student_id: int) -> list[dict[str, Any]]:
        return _rows(
            self.conn.execute(
                "SELECT * FROM travel_entries WHERE student_id = ? "
                "ORDER BY visited_on DESC, id DESC",
                (student_id,),
            )
        )

    def update_travel_entry(self, entry_id: int, **fields: Any) -> None:
        allowed = {
            "state", "park_key", "title", "story", "visited_on",
            "favorite_moment", "would_return", "requirements",
        }
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return
        assignments = ", ".join(f"{k} = ?" for k in updates)
        self.conn.execute(
            f"UPDATE travel_entries SET {assignments} WHERE id = ?",
            (*updates.values(), entry_id),
        )
        self.conn.commit()

    def assign_open_travel_entries(
        self, student_id: int, count: int, due_date: str, requirements: str = ""
    ) -> list[int]:
        """Parent assigns him to pick and write about `count` trips of his
        own choosing, due by `due_date` -- unlike `schedule_travel_entry`,
        there's no specific destination decided yet. Creates `count` blank
        stubs (empty state/title, the signal `pages/9_Landons_Travels.py`
        uses to tell an open pick apart from a parent-assigned specific
        trip); he fills in the state, title, and story himself when he
        writes each one up."""
        ids = []
        for _ in range(count):
            entry_id = self.add_travel_entry(
                student_id, "", due_date, status="planned", requirements=requirements
            )
            self.schedule_travel_entry(entry_id, due_date)
            ids.append(entry_id)
        return ids

    def open_travel_assignment_id(self, student_id: int) -> int | None:
        """The oldest open 'pick a trip' assignment still waiting to be written --
        a scheduled, still-planned stub with no destination chosen yet (empty
        state and title, the same signal the journal page uses). Used to route a
        fresh write-up into an existing assignment instead of leaving that
        assignment orphaned as a phantom to-do when he writes a trip up outside
        the assigned box (reported)."""
        row = self.conn.execute(
            "SELECT id FROM travel_entries WHERE student_id = ? AND status = 'planned' "
            "AND active = 1 AND scheduled_for IS NOT NULL "
            "AND COALESCE(state, '') = '' AND COALESCE(title, '') = '' "
            "ORDER BY scheduled_for, id LIMIT 1",
            (student_id,),
        ).fetchone()
        return row["id"] if row else None

    def schedule_travel_entry(self, entry_id: int, scheduled_for: str | None) -> None:
        """Assigns (or clears, with `None`) the day a parent wants this
        trip written up by. Assigning a date also unlocks it (`active =
        1`) -- same reasoning as `schedule_life_skill`/`schedule_project_step`:
        picking a real day through the move control is itself how a
        backlogged story comes back out, one action instead of two.
        Clearing the date (`None`) deliberately does *not* re-lock it,
        same as those two."""
        if scheduled_for:
            self.conn.execute(
                "UPDATE travel_entries SET scheduled_for = ?, active = 1 WHERE id = ?",
                (scheduled_for, entry_id),
            )
        else:
            self.conn.execute(
                "UPDATE travel_entries SET scheduled_for = ? WHERE id = ?",
                (scheduled_for, entry_id),
            )
        self.conn.commit()

    def set_travel_entry_active(self, entry_id: int, active: bool) -> None:
        """Moves a trip between Backlog and the plan, same shape as
        `set_life_skill_active`/`set_project_step_active` -- purely a
        visibility flag layered on top of `status`, never touching it. A
        completed entry is never offered this (see `_render_entry`'s own
        exclusion), so nothing here needs to guard against re-backlogging
        an already-approved trip."""
        self.conn.execute(
            "UPDATE travel_entries SET active = ? WHERE id = ?", (int(active), entry_id)
        )
        self.conn.commit()

    def submit_travel_entry(self, entry_id: int) -> None:
        """The story's been written (whether this is a first pass on a
        parent-assigned stub or a resubmission after being sent back) --
        now it's waiting on a parent to read it."""
        self.conn.execute(
            "UPDATE travel_entries SET status = 'submitted' WHERE id = ?", (entry_id,)
        )
        self.conn.commit()

    def send_travel_entry_back(self, entry_id: int, note: str = "") -> None:
        self.conn.execute(
            "UPDATE travel_entries SET status = 'needs_revision', revision_note = ? WHERE id = ?",
            (note, entry_id),
        )
        self.conn.commit()

    def approve_travel_entry(self, entry_id: int, feedback: str = "") -> None:
        """Marks the entry completed and logs its flat Writing + Social
        Studies credit in the same action -- one click does both, the same
        way approving a lesson (`log_activity(..., lesson_id=...)`) flips
        its status as a side effect of logging the credit rather than as a
        separate step. The existing manual "Log hours" flow on the journal
        page stays available afterward for anything that earned more than
        the flat default.

        `feedback` is optional praise/comments shown alongside the approved
        entry -- unlike `revision_note`, it isn't asking him to fix
        anything, so it doesn't change the review outcome or block
        approval the way a missing revision note would."""
        entry = _row(
            self.conn.execute("SELECT * FROM travel_entries WHERE id = ?", (entry_id,))
        )
        if entry is None:
            return
        self.log_activity(
            student_id=entry["student_id"],
            title=entry["title"] or f"Travel journal -- {entry['state']}",
            tier=config.TIER_CHOICE,
            primary_subject="writing",
            minutes=config.TRAVEL_JOURNAL_WRITING_MINUTES + config.TRAVEL_JOURNAL_SOCIAL_STUDIES_MINUTES,
            subject_credits={
                "writing": config.TRAVEL_JOURNAL_WRITING_MINUTES,
                "social_studies": config.TRAVEL_JOURNAL_SOCIAL_STUDIES_MINUTES,
            },
            occurred_on=entry["visited_on"],
            description=entry["story"],
            source="travel_journal",
        )
        # Fresh feedback is always unread -- there's nothing to preserve
        # from before an entry was ever approved.
        self.conn.execute(
            "UPDATE travel_entries SET status = 'completed', parent_feedback = ?, "
            "feedback_read_at = NULL, feedback_reply = '' WHERE id = ?",
            (feedback, entry_id),
        )
        self.conn.commit()

    def set_travel_entry_feedback(self, entry_id: int, feedback: str) -> None:
        """Fixing or rewording feedback after the fact (the Edit form on an
        already-completed entry) -- the only other place parent_feedback
        gets set is `approve_travel_entry`, which only runs once. Marks it
        unread again so he actually sees the revision, but only if the
        text genuinely changed -- saving the rest of an edit (state, story)
        without touching feedback shouldn't re-flag something he already
        read."""
        entry = _row(
            self.conn.execute(
                "SELECT parent_feedback FROM travel_entries WHERE id = ?", (entry_id,)
            )
        )
        if entry is None:
            return
        if entry["parent_feedback"] == feedback:
            return
        # His old reply was about the old text -- clearing it along with
        # feedback_read_at, not just the read timestamp, so a parent never
        # sees a reply sitting next to feedback it doesn't actually match.
        self.conn.execute(
            "UPDATE travel_entries SET parent_feedback = ?, feedback_read_at = NULL, "
            "feedback_reply = '' WHERE id = ?",
            (feedback, entry_id),
        )
        self.conn.commit()

    def mark_travel_feedback_read(self, entry_id: int, reply: str) -> None:
        """A click alone isn't evidence he read anything -- `reply` is his
        own take on something specific from the feedback, required (see
        config.TRAVEL_JOURNAL_FEEDBACK_REPLY_MIN_WORDS -- enforced by the
        caller, same "downgrade, don't block" pattern the story's word
        count uses) so a parent has something real to judge rather than a
        bare timestamp. Stored alongside feedback_read_at so it shows up
        right next to the "he read this" badge."""
        self.conn.execute(
            "UPDATE travel_entries SET feedback_read_at = ?, feedback_reply = ? WHERE id = ?",
            (datetime.now().isoformat(timespec="seconds"), reply, entry_id),
        )
        self.conn.commit()

    def unread_travel_feedback(self, student_id: int) -> list[dict[str, Any]]:
        """Approved entries with feedback he hasn't acknowledged yet --
        Home's "please read" card. A blank parent_feedback isn't included:
        nothing to read means nothing to mark as read."""
        return _rows(
            self.conn.execute(
                "SELECT * FROM travel_entries WHERE student_id = ? AND status = 'completed' "
                "AND parent_feedback != '' AND feedback_read_at IS NULL "
                "ORDER BY id DESC",
                (student_id,),
            )
        )

    def travel_feedback_read_today(self, student_id: int, today: str) -> list[dict[str, Any]]:
        """Feedback he acknowledged today -- lets Home show a ✅ for it
        (same "stays on the roster today, then drops off" pattern the
        Lessons card uses via weekly.today_subject_status) instead of the
        item just silently vanishing the instant he replies, with no
        confirmation it actually went through."""
        return _rows(
            self.conn.execute(
                "SELECT * FROM travel_entries WHERE student_id = ? AND status = 'completed' "
                "AND parent_feedback != '' AND substr(feedback_read_at, 1, 10) = ? "
                "ORDER BY id DESC",
                (student_id, today),
            )
        )

    def due_travel_entries(self, student_id: int, today: str) -> list[dict[str, Any]]:
        """Assigned entries still needing his attention: scheduled for
        today or earlier, not yet approved, and not backlogged. Includes
        'submitted' ones too (waiting on a parent, not him) so Home can
        show the real review-gate marker instead of just due/not-due --
        same reasoning as `weekly.today_subject_status` for lessons. The
        `active` check is belt-and-suspenders against a parent backlogging
        an already-scheduled entry by hand afterward, same as
        `due_life_skills`."""
        return _rows(
            self.conn.execute(
                "SELECT * FROM travel_entries WHERE student_id = ? AND scheduled_for IS NOT NULL "
                "AND scheduled_for <= ? AND status != 'completed' AND active = 1 "
                "ORDER BY scheduled_for, id",
                (student_id, today),
            )
        )

    def upcoming_travel_entries(self, student_id: int, after: str) -> list[dict[str, Any]]:
        """Assigned entries not due yet -- scheduled strictly after
        `after`, not yet approved, not backlogged. Feeds Home's "N more
        assigned this week" hint, mirroring `upcoming_life_skills`."""
        return _rows(
            self.conn.execute(
                "SELECT * FROM travel_entries WHERE student_id = ? AND scheduled_for IS NOT NULL "
                "AND scheduled_for > ? AND status != 'completed' AND active = 1 "
                "ORDER BY scheduled_for, id",
                (student_id, after),
            )
        )

    def travel_entries_for_week(self, student_id: int, week_start: str) -> list[dict[str, Any]]:
        """Every entry assigned inside the 5-day span starting `week_start`
        (Mon-Fri), any status -- the Week grid shows the whole week's plan,
        mirroring `life_skills_for_week`."""
        week_end = (date.fromisoformat(week_start) + timedelta(days=4)).isoformat()
        return _rows(
            self.conn.execute(
                "SELECT * FROM travel_entries WHERE student_id = ? AND scheduled_for IS NOT NULL "
                "AND scheduled_for BETWEEN ? AND ? ORDER BY scheduled_for, id",
                (student_id, week_start, week_end),
            )
        )

    def delete_travel_entry(self, entry_id: int) -> None:
        self.conn.execute("DELETE FROM travel_entries WHERE id = ?", (entry_id,))
        self.conn.commit()

    # -- Check-In (daily feelings journal) -------------------------------------

    def save_journal_entry(
        self, student_id: int, entry_date: str, feeling: str, note: str = ""
    ) -> int:
        """Every check-in is its own row -- a second one the same day sits
        alongside the first rather than replacing it, so a rough afternoon
        doesn't erase a fine morning from the record.

        created_at is stamped here in local time rather than left to the
        column's `datetime('now')` default (UTC) -- multiple entries in a
        day need a time-of-day a parent can actually read against the wall
        clock, not one that's off by the server's UTC offset."""
        cur = self.conn.execute(
            "INSERT INTO journal_entries (student_id, entry_date, feeling, note, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (student_id, entry_date, feeling, note, datetime.now().isoformat(sep=" ", timespec="seconds")),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def list_journal_entries(self, student_id: int, limit: int = 60) -> list[dict[str, Any]]:
        return _rows(
            self.conn.execute(
                "SELECT * FROM journal_entries WHERE student_id = ? "
                "ORDER BY entry_date DESC, id DESC LIMIT ?",
                (student_id, limit),
            )
        )

    def journal_entry_for_date(self, student_id: int, entry_date: str) -> dict[str, Any] | None:
        """Most recent check-in for that date, if any -- there can be more
        than one now, so this is "has he checked in today," not "the" entry."""
        return _row(
            self.conn.execute(
                "SELECT * FROM journal_entries WHERE student_id = ? AND entry_date = ? "
                "ORDER BY id DESC LIMIT 1",
                (student_id, entry_date),
            )
        )

    def delete_journal_entry(self, entry_id: int) -> None:
        self.conn.execute("DELETE FROM journal_entries WHERE id = ?", (entry_id,))
        self.conn.commit()

    # -- Big Projects (multi-step, sprint-style creative projects) ------------

    def list_big_projects(self, student_id: int) -> list[dict[str, Any]]:
        return _rows(
            self.conn.execute(
                "SELECT * FROM big_projects WHERE student_id = ? "
                "ORDER BY sort_order, id",
                (student_id,),
            )
        )

    def add_big_project(
        self,
        student_id: int,
        title: str,
        vision: str = "",
        kind: str = "steps",
        mode: str = "linear",
    ) -> int:
        if mode not in ("linear", "choice"):
            raise ValueError(f"invalid big project mode: {mode}")
        next_order = self.conn.execute(
            "SELECT COALESCE(MAX(sort_order), -1) + 1 FROM big_projects WHERE student_id = ?",
            (student_id,),
        ).fetchone()[0]
        cur = self.conn.execute(
            "INSERT INTO big_projects (student_id, title, vision, sort_order, kind, mode) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (student_id, title, vision, next_order, kind, mode),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def ensure_travel_log_project(self, student_id: int) -> int:
        """Folds the *existing* Travel Journal in as its own Big Project --
        a folder around it, nothing more. `travel_entries` itself is
        completely untouched: no new column there, no change to its review
        gate, its credit, or its due-date model. This just gives it a
        `big_projects` row of `kind='travel_log'` so it can sit organized
        alongside other projects on the Checklist tab, whose card (see
        pages/7_Big_Projects.py) shows a trip-count summary and links out
        to the real Travels page rather than rendering project_steps rows
        -- there are none, and never will be, for this kind.

        Idempotent: a student only ever gets one, found by `kind` rather
        than by title (a parent renaming it must not spawn a duplicate).
        Returns the existing one's id if already present.
        """
        existing = self.conn.execute(
            "SELECT id FROM big_projects WHERE student_id = ? AND kind = 'travel_log'",
            (student_id,),
        ).fetchone()
        if existing:
            return int(existing["id"])
        return self.add_big_project(
            student_id, "Travel Log",
            "Every trip he's written up, all in one place.",
            kind="travel_log",
        )

    # The step-by-step plan behind the "My Business" project -- bite-size, real,
    # and ordered the way a kid would actually start a yard-work business. All
    # credited to Occupational Education (the WA subject the work already logs
    # to via the money log), so progress here is real school time. Kept concrete
    # and few: a 13-year-old sees a short, finishable list, not a syllabus.
    _BUSINESS_STEPS: tuple[tuple[str, str], ...] = (
        ("Name your business & pick what you'll offer",
         "Open the My Business page. Choose a business name and tick the jobs "
         "you'll do (raking, bagging, clearing walkways). Set a fair price for "
         "each one."),
        ("Make your flyer",
         "Fill in your slogan and a line about why you're good at this, then "
         "download your flyer and print a stack of them."),
        ("Practice your door-knock",
         "Read your door-knock script out loud a few times until it feels easy. "
         "Practice on a parent first."),
        ("Get your first 3 customers",
         "Hand out flyers and knock on doors in your area. Your goal: line up "
         "three yards to do."),
        ("Do the work & log every job",
         "Do a great job on each yard. After each one, log it in My Business -- "
         "the date, who it was for, what you charged -- and hand them a receipt."),
        ("Count your money & plan what's next",
         "Look at your totals: how much did you earn, spend, and keep? Decide "
         "what to do with your profit and whether to add a new service."),
    )

    def ensure_business_project(self, student_id: int) -> int:
        """Folds Landon's 'start a little business' project in as a real Big
        Project on his board, so the hands-on work on the My Business page has a
        visible step-by-step plan beside his academic projects. Uses
        `kind='business'` -- it renders like an ordinary steps project (progress
        bar, backlog, 'work on this one' pick) with none of the travel-log
        special-casing, and stays out of the starter-catalog machinery, which
        keys off `kind='steps'` and project title.

        Idempotent by `kind` (a parent renaming it won't spawn a duplicate), and
        seeds the kid-friendly step list once on first creation -- the first step
        active (To Do), the rest in Backlog to pull up as he goes. Returns the
        existing one's id if already present.
        """
        existing = self.conn.execute(
            "SELECT id FROM big_projects WHERE student_id = ? AND kind = 'business'",
            (student_id,),
        ).fetchone()
        if existing:
            return int(existing["id"])
        project_id = self.add_big_project(
            student_id, "My Yard Business",
            "Start and run a real neighborhood yard-work business, step by step.",
            kind="business",
        )
        for i, (title, description) in enumerate(self._BUSINESS_STEPS):
            self.add_project_step(
                project_id, title, description=description,
                credit_subject="occupational_education",
                active=(i == 0),
            )
        return project_id

    def set_big_project_shelved(self, project_id: int, shelved: bool) -> None:
        """"Not an interest" -- a reversible parent-only back-burner, not a
        delete. Unlike delete_big_project, a shelved row survives migrate()'s
        catalog top-up (_backfill_big_project_catalog matches on title
        regardless of shelved), so shelving one of the starter catalog
        projects actually sticks across restarts instead of it quietly
        reappearing.

        Shelving the project he's actually working on this year also clears
        that pick -- "not an interest" and "the one you're working on" can't
        both be true, and leaving the old pick in place would have Friday's
        nudge (and everything else that reads active_big_project) still
        pointing at a project he just said he doesn't want."""
        self.conn.execute(
            "UPDATE big_projects SET shelved = ? WHERE id = ?", (int(shelved), project_id)
        )
        if shelved and self.get_setting("active_big_project_id") == str(project_id):
            self.set_setting("active_big_project_id", "")
        self.conn.commit()

    def active_big_project(self, student_id: int) -> dict[str, Any] | None:
        """The one project he's actually committed to working through this
        year, chosen on Big Projects -- Friday's nudge points at this
        specifically instead of guessing at an arbitrary project with steps
        left. None until he's deliberately picked one, which is the point:
        there's no default. Self-healing if the chosen project was since
        deleted -- the lookup just comes back empty, same as never having
        picked one, with nothing extra to clean up.
        """
        raw = self.get_setting("active_big_project_id")
        if not raw:
            return None
        return _row(
            self.conn.execute(
                "SELECT * FROM big_projects WHERE id = ? AND student_id = ?",
                (int(raw), student_id),
            )
        )

    def set_active_big_project(self, project_id: int | None) -> None:
        self.set_setting("active_big_project_id", str(project_id) if project_id else "")

    def list_project_steps(self, project_id: int) -> list[dict[str, Any]]:
        return _rows(
            self.conn.execute(
                "SELECT * FROM project_steps WHERE project_id = ? "
                "ORDER BY sort_order, id",
                (project_id,),
            )
        )

    def project_steps_for_week(self, student_id: int, week_start: str) -> list[dict[str, Any]]:
        """Every step assigned inside the 5-day span starting `week_start`
        (Mon-Fri), any project, any active/completed state -- mirrors
        life_skills_for_week, the raw material for the unified weekly
        board. Unlike list_project_steps, this needs a join: project_steps
        has no student_id of its own, only project_id -> big_projects."""
        week_end = (date.fromisoformat(week_start) + timedelta(days=4)).isoformat()
        return _rows(
            self.conn.execute(
                "SELECT project_steps.* FROM project_steps "
                "JOIN big_projects ON big_projects.id = project_steps.project_id "
                "WHERE big_projects.student_id = ? AND project_steps.scheduled_for IS NOT NULL "
                "AND project_steps.scheduled_for BETWEEN ? AND ? "
                "ORDER BY project_steps.scheduled_for, project_steps.sort_order, project_steps.id",
                (student_id, week_start, week_end),
            )
        )

    def due_project_steps(self, student_id: int, today: str) -> list[dict[str, Any]]:
        """Big Project steps assigned to a day that still need doing: scheduled
        for today or earlier, not yet done, still active. Mirrors
        `due_life_skills` (same "a missed assignment never silently vanishes"
        rule) but needs the big_projects join, since a step has no student_id of
        its own. Carries the parent project's title along for the label. The
        Travel Log project is excluded -- its "steps" are trips, surfaced on
        Home through the Travel Journal card, not as project steps."""
        return _rows(
            self.conn.execute(
                "SELECT project_steps.*, big_projects.title AS project_title "
                "FROM project_steps "
                "JOIN big_projects ON big_projects.id = project_steps.project_id "
                "WHERE big_projects.student_id = ? AND big_projects.kind != 'travel_log' "
                "AND project_steps.scheduled_for IS NOT NULL "
                "AND project_steps.scheduled_for <= ? "
                "AND project_steps.completed_on IS NULL AND project_steps.active = 1 "
                "ORDER BY project_steps.scheduled_for, project_steps.sort_order, project_steps.id",
                (student_id, today),
            )
        )

    def submitted_project_steps(self, student_id: int) -> list[dict[str, Any]]:
        """Project steps he's turned in and that are waiting on a parent to
        review -- the source of the "needs review" prompt in Mission Control,
        the same way a submitted lesson shows there. Carries the project title
        for the label."""
        return _rows(
            self.conn.execute(
                "SELECT project_steps.*, big_projects.title AS project_title "
                "FROM project_steps "
                "JOIN big_projects ON big_projects.id = project_steps.project_id "
                "WHERE big_projects.student_id = ? AND big_projects.kind != 'travel_log' "
                "AND project_steps.status = 'submitted' "
                "ORDER BY project_steps.scheduled_for, project_steps.sort_order, project_steps.id",
                (student_id,),
            )
        )

    def add_project_step(
        self,
        project_id: int,
        title: str,
        description: str = "",
        materials: str = "",
        credit_subject: str = "occupational_education",
        min_days: int = 1,
        max_days: int = 1,
        active: bool = False,
        parent_step_id: int | None = None,
    ) -> int:
        """`active=False` by default -- a freshly added step (by hand, or
        from the AI chunker's own insertion loop) starts in the Backlog,
        same as any other new story, rather than immediately committed to
        the current plan. A parent pulls it into To Do explicitly (see
        `set_project_step_active`) when they're ready to work on it. The
        starter catalog is a deliberate exception: `_insert_big_project`
        writes its own rows directly rather than through this method, so
        its steps keep coming in already-visible, matching how the catalog
        has always worked.

        `parent_step_id` only means anything on a `mode='choice'` project
        (see `big_projects.mode`) -- it's simply unused on an ordinary
        linear one, where `sort_order` alone still decides the sequence."""
        next_order = self.conn.execute(
            "SELECT COALESCE(MAX(sort_order), -1) + 1 FROM project_steps WHERE project_id = ?",
            (project_id,),
        ).fetchone()[0]
        cur = self.conn.execute(
            "INSERT INTO project_steps "
            "(project_id, sort_order, title, description, materials, credit_subject, "
            " min_days, max_days, active, parent_step_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (project_id, next_order, title, description, materials, credit_subject,
             max(1, min_days), max(min_days, max_days), int(active), parent_step_id),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def move_project_step(self, step_id: int, direction: str) -> None:
        """Reprioritize a linear project's step sequence -- the one thing
        the shared move control was never built for (it moves a story
        between a day and Backlog, never *within* an already-committed
        order). `add_project_step` only ever appends (`MAX(sort_order)+1`),
        so without this, changing which step comes next meant deleting and
        re-adding every step after it in the new order.

        `direction` is `'up'` or `'down'`; swaps `sort_order` with whichever
        sibling in the same project currently sits immediately before/after
        this one in `list_project_steps`' own `ORDER BY sort_order, id` --
        the same ordering every caller already renders from, so a swap here
        is guaranteed to move the step exactly one visible slot. A no-op at
        either end of the list (nothing to swap with) rather than an error --
        the UI just disables that direction's button there instead."""
        step = _row(
            self.conn.execute("SELECT * FROM project_steps WHERE id = ?", (step_id,))
        )
        if step is None:
            return
        siblings = self.list_project_steps(step["project_id"])
        index = next((i for i, s in enumerate(siblings) if s["id"] == step_id), None)
        if index is None:
            return
        neighbor_index = index - 1 if direction == "up" else index + 1
        if neighbor_index < 0 or neighbor_index >= len(siblings):
            return
        neighbor = siblings[neighbor_index]
        self.conn.execute(
            "UPDATE project_steps SET sort_order = ? WHERE id = ?",
            (neighbor["sort_order"], step_id),
        )
        self.conn.execute(
            "UPDATE project_steps SET sort_order = ? WHERE id = ?",
            (step["sort_order"], neighbor["id"]),
        )
        self.conn.commit()

    def set_project_step_done(self, step_id: int, completed: bool) -> None:
        """A parent's direct done/undone toggle -- keeps `status` in step with
        `completed_on` so it agrees with the review gate (done -> completed,
        undone -> back to planned)."""
        self.conn.execute(
            "UPDATE project_steps SET completed_on = ?, status = ? WHERE id = ?",
            (
                date.today().isoformat() if completed else None,
                "completed" if completed else "planned",
                step_id,
            ),
        )
        self.conn.commit()

    def submit_project_step(self, step_id: int, submission: str = "") -> None:
        """He's finished this step (a first pass, or a resubmit after it was
        sent back) -- now it's waiting on a parent to review it. `submission`
        is his optional note on what he did, for a digital review; a step he
        did off-screen (built something, went somewhere) just submits with an
        empty note and gets the same manual review."""
        self.conn.execute(
            "UPDATE project_steps SET status = 'submitted', submission = ? WHERE id = ?",
            (submission, step_id),
        )
        self.conn.commit()

    def send_project_step_back(self, step_id: int, feedback: str = "") -> None:
        """Not there yet -- back to him to redo, with an optional note on what
        to fix (mirrors send_lesson_back / send_travel_entry_back)."""
        self.conn.execute(
            "UPDATE project_steps SET status = 'needs_revision', feedback = ? WHERE id = ?",
            (feedback, step_id),
        )
        self.conn.commit()

    def approve_project_step(self, step_id: int) -> None:
        """Approved -- the step is done. Sets `completed_on` (what the whole
        checklist, progress count, and choice-mode chain already read) and the
        matching status in one action, same as approving a lesson or a trip --
        and logs its instructional hours in the same act (a Big Project step used
        to credit *nothing* toward the hour floor, reported as under-counting)."""
        self.conn.execute(
            "UPDATE project_steps SET status = 'completed', completed_on = ? WHERE id = ?",
            (date.today().isoformat(), step_id),
        )
        self.conn.commit()
        self._log_project_step_hours(step_id)

    def _log_project_step_hours(self, step_id: int) -> None:
        """Credit a completed Big Project step's default block of instructional
        time, once. Guarded on source+title so re-approving (or the migrate-time
        backfill) never double-counts -- same idempotency `_backfill_life_skill_
        credits` relies on."""
        row = _row(self.conn.execute(
            "SELECT ps.title AS title, ps.credit_subject AS credit_subject, "
            "ps.completed_on AS completed_on, bp.student_id AS student_id "
            "FROM project_steps ps JOIN big_projects bp ON bp.id = ps.project_id "
            "WHERE ps.id = ?",
            (step_id,),
        ))
        if row is None or not row["completed_on"]:
            return
        subject = row["credit_subject"] or "occupational_education"
        already = self.conn.execute(
            "SELECT 1 FROM activities WHERE student_id = ? AND source = 'big_projects' "
            "AND title = ? LIMIT 1",
            (row["student_id"], row["title"]),
        ).fetchone()
        if already:
            return
        self.log_activity(
            student_id=row["student_id"],
            title=row["title"],
            tier=config.TIER_PROJECTS,
            primary_subject=subject,
            minutes=config.PROJECT_STEP_DEFAULT_MINUTES,
            subject_credits={subject: config.PROJECT_STEP_DEFAULT_MINUTES},
            occurred_on=row["completed_on"],
            description=f"Completed the '{row['title']}' project step.",
            source="big_projects",
        )

    def set_project_step_active(self, step_id: int, active: bool) -> None:
        """Moves a step between Backlog and To Do -- the freedom to pick a
        story off wherever it currently sits, same flow as a lesson's own
        Backlog. Never touches `completed_on`: an already-done step stays
        visible regardless of this flag (see the `active OR completed_on`
        filter at the call sites), the same reasoning
        `set_life_skill_active` already gives for its own skill."""
        self.conn.execute(
            "UPDATE project_steps SET active = ? WHERE id = ?", (int(active), step_id)
        )
        self.conn.commit()

    def schedule_project_step(self, step_id: int, scheduled_for: str | None) -> None:
        """Assigning a date also unlocks (`active = 1`) -- same reasoning as
        `schedule_life_skill`. Clearing the date does not re-lock it."""
        if scheduled_for:
            self.conn.execute(
                "UPDATE project_steps SET scheduled_for = ?, active = 1 WHERE id = ?",
                (scheduled_for, step_id),
            )
        else:
            self.conn.execute(
                "UPDATE project_steps SET scheduled_for = ? WHERE id = ?",
                (scheduled_for, step_id),
            )
        self.conn.commit()

    def delete_project_step(self, step_id: int) -> None:
        self.conn.execute("DELETE FROM project_steps WHERE id = ?", (step_id,))
        self.conn.commit()

    def _insert_big_project(
        self,
        student_id: int,
        sort_order: int,
        title: str,
        vision: str,
        steps: Sequence[tuple[str, str, str, str, int, int]],
    ) -> int:
        project_id = self.conn.execute(
            "INSERT INTO big_projects (student_id, title, vision, sort_order) "
            "VALUES (?, ?, ?, ?)",
            (student_id, title, vision, sort_order),
        ).lastrowid
        for step_order, (
            step_title, description, materials, credit_subject, min_days, max_days,
        ) in enumerate(steps):
            self.conn.execute(
                "INSERT INTO project_steps "
                "(project_id, sort_order, title, description, materials, credit_subject, "
                " min_days, max_days) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (project_id, step_order, step_title, description, materials, credit_subject,
                 min_days, max_days),
            )
        return int(project_id)

    def seed_big_projects(self, student_id: int) -> int:
        """Seed the starter catalog, once -- a family that already added its
        own project (or deleted every starter one on purpose) never gets it
        pushed back on them. `_backfill_big_project_catalog` is the top-up
        path for a family that already seeded before the catalog grew.

        Checked by `kind = 'steps'` only, not "any project at all" -- every
        student now gets an automatic `kind='travel_log'` row starting on
        their very first page view (see `ensure_travel_log_project`), which
        must never itself count as "already seeded," or this would silently
        stop doing anything for every family from day one."""
        if any(p["kind"] == "steps" for p in self.list_big_projects(student_id)):
            return 0
        for order, (title, vision, steps) in enumerate(BIG_PROJECT_CATALOG):
            self._insert_big_project(student_id, order, title, vision, steps)
        self.conn.commit()
        return len(BIG_PROJECT_CATALOG)

    def _backfill_big_project_catalog(self) -> None:
        """Top up a family that already seeded projects with any catalog
        projects they're missing -- `seed_big_projects` only fires once per
        student, so a family that seeded before the catalog grew (e.g. the
        podcast and toy photography projects, added after the Lego film)
        would otherwise never see them at all. Matched by title, shelved or
        not, so a project the parent shelved (see set_big_project_shelved)
        stays gone -- it's still a row, just not a *missing* one. Never
        touches a project that's already there.

        `kind = 'steps'` only -- every student now gets an automatic
        `kind='travel_log'` row from `ensure_travel_log_project` starting on
        their very first page view (see page_setup), which is not "the
        family seeded the starter catalog" and must never be read as one.
        Without this filter, that one automatic row alone would satisfy the
        "already has something, so top up what's missing" check below and
        silently inject the entire starter catalog for a family that never
        asked for it -- caught by test_backlog_tab_groups_a_projects_
        remaining_steps_by_title, which added exactly one custom project and
        got the whole catalog back along with it.
        """
        for row in self.conn.execute("SELECT id FROM students"):
            student_id = row["id"]
            existing_titles = {
                r["title"]
                for r in self.conn.execute(
                    "SELECT title FROM big_projects WHERE student_id = ? AND kind = 'steps'",
                    (student_id,),
                )
            }
            if not existing_titles:
                continue  # never seeded at all -- seed_big_projects handles that path
            next_order = self.conn.execute(
                "SELECT COALESCE(MAX(sort_order), -1) + 1 FROM big_projects WHERE student_id = ?",
                (student_id,),
            ).fetchone()[0]
            for title, vision, steps in BIG_PROJECT_CATALOG:
                if title in existing_titles:
                    continue
                self._insert_big_project(student_id, next_order, title, vision, steps)
                next_order += 1

    def _backfill_big_project_step_content(self) -> None:
        """Keeps an already-seeded starter project's step text (and pace)
        in sync with BIG_PROJECT_CATALOG when the catalog copy itself is
        revised (e.g. adding more detail, or adding day-range guidance).
        Unlike life skills' backfill this isn't guarding a parent's own
        edit -- there's no per-step edit UI -- so it overwrites
        unconditionally rather than only when blank. Matched by (project
        title, step title); never touches `completed_on`, so a step he's
        already checked off stays checked."""
        for project_title, _, steps in BIG_PROJECT_CATALOG:
            for project in _rows(
                self.conn.execute(
                    "SELECT id FROM big_projects WHERE title = ?", (project_title,)
                )
            ):
                for step_title, description, materials, credit_subject, min_days, max_days in steps:
                    self.conn.execute(
                        "UPDATE project_steps SET description = ?, materials = ?, "
                        "credit_subject = ?, min_days = ?, max_days = ? "
                        "WHERE project_id = ? AND title = ?",
                        (description, materials, credit_subject, min_days, max_days,
                         project["id"], step_title),
                    )

    # -- Core life skills -----------------------------------------------------

    def list_life_skills(self, student_id: int) -> list[dict[str, Any]]:
        return _rows(
            self.conn.execute(
                "SELECT * FROM life_skills WHERE student_id = ? "
                "ORDER BY category, sort_order, id",
                (student_id,),
            )
        )

    def add_life_skill(
        self,
        student_id: int,
        title: str,
        category: str = "General",
        description: str = "",
        credit_subject: str = "occupational_education",
        materials: str = "",
    ) -> int:
        cur = self.conn.execute(
            "INSERT INTO life_skills "
            "(student_id, title, category, description, credit_subject, materials) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (student_id, title, category, description, credit_subject, materials),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def set_life_skill_done(
        self, skill_id: int, completed: bool, notes: str = ""
    ) -> None:
        """The bare done/undone toggle. Keeps `status` in step with
        `completed_on` (done -> 'approved', undone -> 'assigned') so the two
        never disagree -- the parent "Log time" form, which stamps done through
        here rather than through the submit gate, still leaves a coherent row."""
        self.conn.execute(
            "UPDATE life_skills SET completed_on = ?, status = ?, "
            "notes = CASE WHEN ? != '' THEN ? ELSE notes END WHERE id = ?",
            (
                date.today().isoformat() if completed else None,
                config.LIFE_SKILL_APPROVED if completed else config.LIFE_SKILL_ASSIGNED,
                notes,
                notes,
                skill_id,
            ),
        )
        self.conn.commit()

    def submit_life_skill(self, skill_id: int) -> None:
        """He marks a life skill done -- but as a *submission* now, not the
        finished-and-counted event it used to be. Sets status to 'submitted'
        (waiting on a parent) and logs no hours; nothing counts toward
        Occupational Education, XP, or a badge until a parent approves it. This
        is the fix for a skill he ticked done by accident silently counting,
        with no way for a parent to catch it first. Clears any prior send-back
        feedback -- he's answering it by turning the work in again."""
        self.conn.execute(
            "UPDATE life_skills SET status = ?, feedback = NULL WHERE id = ?",
            (config.LIFE_SKILL_SUBMITTED, skill_id),
        )
        self.conn.commit()

    def send_life_skill_back(self, skill_id: int, feedback: str = "") -> None:
        """A parent sends a submitted life skill back for more work. Status ->
        'needs_revision' with the note he'll see, and `completed_on` is left
        clear (it was never set -- approval is the only thing that sets it), so
        no hours and no badge. Mirrors send_lesson_back for written work."""
        self.conn.execute(
            "UPDATE life_skills SET status = ?, feedback = ?, completed_on = NULL "
            "WHERE id = ?",
            (config.LIFE_SKILL_NEEDS_REVISION, feedback, skill_id),
        )
        self.conn.commit()

    def reopen_life_skill(self, skill_id: int) -> None:
        """Undo a completion -- the parent 'uncheck' that was missing. Clears
        `completed_on`, drops the skill back to 'assigned', and removes the
        occ-ed hours that approval logged so an accidental "done" doesn't leave
        Compliance overcounting (reported: "landon accidentally completed two he
        did not do but i cant figure out how to uncheck them").

        It removes exactly the activity row approval created when that's known
        (`logged_activity_id`); for an older completion logged before this
        column existed it falls back to the single life-skills activity that
        matches this skill's title, and leaves the hours alone rather than
        guess when more than one could match."""
        row = self.conn.execute(
            "SELECT * FROM life_skills WHERE id = ?", (skill_id,)
        ).fetchone()
        if row is None:
            return
        skill = dict(row)
        logged_id = skill.get("logged_activity_id")
        if logged_id:
            self.delete_activity(int(logged_id))
        elif skill.get("completed_on"):
            # Legacy completion with no tracked hours row -- best-effort, and
            # only when it's unambiguous, so a separately logged block of real
            # hours for the same skill is never swept away by an undo.
            matches = self.conn.execute(
                "SELECT id FROM activities WHERE student_id = ? AND source = 'life_skills' "
                "AND title = ?",
                (skill["student_id"], skill["title"]),
            ).fetchall()
            if len(matches) == 1:
                self.delete_activity(int(matches[0]["id"]))
        self.conn.execute(
            "UPDATE life_skills SET status = ?, completed_on = NULL, "
            "feedback = NULL, logged_activity_id = NULL WHERE id = ?",
            (config.LIFE_SKILL_ASSIGNED, skill_id),
        )
        self.conn.commit()

    def complete_life_skill(
        self, skill_id: int, *, minutes: int | None = None, notes: str = ""
    ) -> None:
        """Approve a life skill: mark it done, record the approval, AND log its
        instructional time. This is a parent's sign-off -- the one thing that
        sets `completed_on` and counts the skill.

        A life skill IS the app's occupational-education coverage, so finishing
        one should count toward that subject's hours, not just flip a checkbox.
        Marking done via the bare `set_life_skill_done` left completed skills
        with zero logged hours, so Compliance showed Occupational Education at 0
        even after several were finished (reported: "occupations edu shows 0 but
        he has completed 2 or 3 life skills").

        Idempotent: only the not-done -> done transition logs time, so
        re-clicking never double-counts, and the "Log time on a life skill" form
        -- which logs its own hours and then marks done -- keeps using the bare
        setter so it isn't double-charged either. `minutes` overrides the default
        block (config.LIFE_SKILL_DEFAULT_MINUTES) when a real figure is known.
        The activity id it logs is stored on the skill so `reopen_life_skill`
        can remove exactly those hours on an undo."""
        row = self.conn.execute(
            "SELECT * FROM life_skills WHERE id = ?", (skill_id,)
        ).fetchone()
        if row is None:
            return
        skill = dict(row)
        already_done = bool(skill.get("completed_on"))
        self.set_life_skill_done(skill_id, True, notes)
        self.conn.execute(
            "UPDATE life_skills SET status = ? WHERE id = ?",
            (config.LIFE_SKILL_APPROVED, skill_id),
        )
        self.conn.commit()
        if already_done:
            return
        subject = skill.get("credit_subject") or "occupational_education"
        logged = int(minutes) if minutes else config.LIFE_SKILL_DEFAULT_MINUTES
        activity_id = self.log_activity(
            student_id=skill["student_id"],
            title=skill["title"],
            tier=config.TIER_LIFE_SKILLS,
            primary_subject=subject,
            minutes=logged,
            subject_credits={subject: logged},
            description=notes or f"Completed the '{skill['title']}' life skill.",
            source="life_skills",
        )
        self.conn.execute(
            "UPDATE life_skills SET logged_activity_id = ? WHERE id = ?",
            (activity_id, skill_id),
        )
        self.conn.commit()

    def set_life_skill_active(self, skill_id: int, active: bool) -> None:
        """Unlocks or hides a catalog skill from the student view. Never
        touches `completed_on` -- an already-earned skill stays visible to
        him regardless (see the `active OR completed_on` filter at the call
        site), so this only ever affects what's still ahead of him."""
        self.conn.execute(
            "UPDATE life_skills SET active = ? WHERE id = ?", (int(active), skill_id)
        )
        self.conn.commit()

    def schedule_life_skill(self, skill_id: int, scheduled_for: str | None) -> None:
        """Assigns (or clears, with `None`) the specific day a parent picked
        for this skill. Assigning a date also unlocks the skill (`active =
        1`) -- a still-locked skill is invisible on the checklist itself
        (see render_student_life_skills. `active OR completed_on` filter), so
        without this a skill could show up as "due" on Home while linking to
        a checklist page that doesn't display it at all. Clearing the date
        (`None`) deliberately does *not* re-lock it -- taking away an
        already-unlocked skill just because its due-date got cleared would
        be a surprising side effect, same reasoning as `set_life_skill_active`
        never touching `completed_on`. An unscheduled skill otherwise keeps
        working exactly as it always has, available whenever, so a family
        that never touches this stays on the old behavior."""
        if scheduled_for:
            self.conn.execute(
                "UPDATE life_skills SET scheduled_for = ?, active = 1 WHERE id = ?",
                (scheduled_for, skill_id),
            )
        else:
            self.conn.execute(
                "UPDATE life_skills SET scheduled_for = ? WHERE id = ?",
                (scheduled_for, skill_id),
            )
        self.conn.commit()

    def due_life_skills(self, student_id: int, today: str) -> list[dict[str, Any]]:
        """Assigned skills that still need doing: scheduled for today or
        earlier, not yet completed, and still unlocked. Deliberately not
        just `= today` -- see `schedule_life_skill`'s docstring on this
        feature never silently dropping an assignment he missed, the same
        way an unfinished lesson never just vanishes off Home either. The
        `active` check is belt-and-suspenders against a parent re-locking an
        already-scheduled skill by hand afterward -- without it, Home could
        still point at a skill the checklist page itself won't show."""
        return _rows(
            self.conn.execute(
                "SELECT * FROM life_skills WHERE student_id = ? AND scheduled_for IS NOT NULL "
                "AND scheduled_for <= ? AND completed_on IS NULL AND active = 1 "
                "ORDER BY scheduled_for, sort_order, id",
                (student_id, today),
            )
        )

    def submitted_life_skills(self, student_id: int) -> list[dict[str, Any]]:
        """Life skills he's marked done that are waiting on a parent's
        approval -- the review queue's life-skill rows, the same shape
        `submitted_project_steps` gives for steps. Any assigned day, since a
        hand-in waits on you regardless of when it was scheduled."""
        return _rows(
            self.conn.execute(
                "SELECT * FROM life_skills WHERE student_id = ? AND status = ? "
                "ORDER BY scheduled_for, sort_order, id",
                (student_id, config.LIFE_SKILL_SUBMITTED),
            )
        )

    def upcoming_life_skills(self, student_id: int, after: str) -> list[dict[str, Any]]:
        """Assigned skills not due yet -- scheduled strictly after `after`,
        still unlocked, not yet completed. Feeds a "N more assigned this
        week" hint on Home, the same shape as the one lessons already show,
        so a day he hasn't reached yet doesn't just look like nothing was
        ever planned for it."""
        return _rows(
            self.conn.execute(
                "SELECT * FROM life_skills WHERE student_id = ? AND scheduled_for IS NOT NULL "
                "AND scheduled_for > ? AND completed_on IS NULL AND active = 1 "
                "ORDER BY scheduled_for, sort_order, id",
                (student_id, after),
            )
        )

    def life_skills_for_week(self, student_id: int, week_start: str) -> list[dict[str, Any]]:
        """Every skill assigned somewhere in the 5-day span starting
        `week_start` (Mon-Fri) -- regardless of active/completed, so the
        Week grid shows the whole plan for the week, not just what's still
        outstanding (a skill he already finished should still show, marked
        done, the same way a finished lesson does)."""
        week_end = (date.fromisoformat(week_start) + timedelta(days=4)).isoformat()
        return _rows(
            self.conn.execute(
                "SELECT * FROM life_skills WHERE student_id = ? AND scheduled_for IS NOT NULL "
                "AND scheduled_for BETWEEN ? AND ? ORDER BY scheduled_for, sort_order, id",
                (student_id, week_start, week_end),
            )
        )

    def seed_life_skills(self, student_id: int) -> int:
        """Seed the full master catalog, once. Whether a skill starts
        unlocked is the catalog's own `active` default -- see
        `LIFE_SKILL_CATALOG`."""
        existing = self.list_life_skills(student_id)
        if existing:
            return 0
        for order, (category, title, subject, description, materials, active) in enumerate(
            LIFE_SKILL_CATALOG
        ):
            self.conn.execute(
                "INSERT INTO life_skills "
                "(student_id, category, title, credit_subject, description, materials, "
                "active, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (student_id, category, title, subject, description, materials, int(active), order),
            )
        self.conn.commit()
        return len(LIFE_SKILL_CATALOG)

    # -- Coding Camp ------------------------------------------------------------
    # Same shape as Core Life Skills throughout, on purpose -- its own table,
    # its own catalog, its own page, but the same active/backlog gate,
    # schedule/due model, and parent-curated (not agentic) reasoning.

    def list_coding_modules(self, student_id: int) -> list[dict[str, Any]]:
        return _rows(
            self.conn.execute(
                "SELECT * FROM coding_modules WHERE student_id = ? "
                "ORDER BY category, sort_order, id",
                (student_id,),
            )
        )

    def add_coding_module(
        self,
        student_id: int,
        title: str,
        category: str = "General",
        description: str = "",
        credit_subject: str = "occupational_education",
        materials: str = "",
    ) -> int:
        cur = self.conn.execute(
            "INSERT INTO coding_modules "
            "(student_id, title, category, description, credit_subject, materials) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (student_id, title, category, description, credit_subject, materials),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def set_coding_module_done(
        self, module_id: int, completed: bool, notes: str = ""
    ) -> None:
        self.conn.execute(
            "UPDATE coding_modules SET completed_on = ?, "
            "notes = CASE WHEN ? != '' THEN ? ELSE notes END WHERE id = ?",
            (date.today().isoformat() if completed else None, notes, notes, module_id),
        )
        self.conn.commit()
        # A finished coding module is real Occupational-Education time; it used to
        # credit nothing toward the hour floor. Log its default block on the
        # not-done -> done transition, guarded so it never double-counts.
        if completed:
            self._log_coding_module_hours(module_id)

    def _log_coding_module_hours(self, module_id: int) -> None:
        row = _row(self.conn.execute(
            "SELECT student_id, title, credit_subject, completed_on "
            "FROM coding_modules WHERE id = ?",
            (module_id,),
        ))
        if row is None or not row["completed_on"]:
            return
        subject = row["credit_subject"] or "occupational_education"
        already = self.conn.execute(
            "SELECT 1 FROM activities WHERE student_id = ? AND source = 'coding' "
            "AND title = ? LIMIT 1",
            (row["student_id"], row["title"]),
        ).fetchone()
        if already:
            return
        self.log_activity(
            student_id=row["student_id"],
            title=row["title"],
            tier=config.TIER_CODING,
            primary_subject=subject,
            minutes=config.CODING_DEFAULT_MINUTES,
            subject_credits={subject: config.CODING_DEFAULT_MINUTES},
            occurred_on=row["completed_on"],
            description=f"Completed the '{row['title']}' coding module.",
            source="coding",
        )

    def set_coding_module_active(self, module_id: int, active: bool) -> None:
        """Unlocks or hides a catalog module from the student view. Never
        touches `completed_on` -- an already-earned module stays visible to
        him regardless (see the `active OR completed_on` filter at the call
        site), same reasoning `set_life_skill_active` already gives."""
        self.conn.execute(
            "UPDATE coding_modules SET active = ? WHERE id = ?", (int(active), module_id)
        )
        self.conn.commit()

    def schedule_coding_module(self, module_id: int, scheduled_for: str | None) -> None:
        """Assigns (or clears, with `None`) the specific day a parent picked
        for this module -- same reasoning as `schedule_life_skill` throughout,
        including assigning a date also unlocking the module (a still-locked
        module is invisible on the checklist itself) and clearing the date
        deliberately *not* re-locking it."""
        if scheduled_for:
            self.conn.execute(
                "UPDATE coding_modules SET scheduled_for = ?, active = 1 WHERE id = ?",
                (scheduled_for, module_id),
            )
        else:
            self.conn.execute(
                "UPDATE coding_modules SET scheduled_for = ? WHERE id = ?",
                (scheduled_for, module_id),
            )
        self.conn.commit()

    def due_coding_modules(self, student_id: int, today: str) -> list[dict[str, Any]]:
        """Assigned modules that still need doing: scheduled for today or
        earlier, not yet completed, still unlocked -- same reasoning as
        `due_life_skills` throughout."""
        return _rows(
            self.conn.execute(
                "SELECT * FROM coding_modules WHERE student_id = ? AND scheduled_for IS NOT NULL "
                "AND scheduled_for <= ? AND completed_on IS NULL AND active = 1 "
                "ORDER BY scheduled_for, sort_order, id",
                (student_id, today),
            )
        )

    def coding_modules_for_week(self, student_id: int, week_start: str) -> list[dict[str, Any]]:
        """Every module assigned inside the 5-day span starting `week_start`
        (Mon-Fri), any active/completed state -- mirrors life_skills_for_week,
        the raw material for the unified weekly board."""
        week_end = (date.fromisoformat(week_start) + timedelta(days=4)).isoformat()
        return _rows(
            self.conn.execute(
                "SELECT * FROM coding_modules WHERE student_id = ? AND scheduled_for IS NOT NULL "
                "AND scheduled_for BETWEEN ? AND ? ORDER BY scheduled_for, sort_order, id",
                (student_id, week_start, week_end),
            )
        )

    def delete_coding_module(self, module_id: int) -> None:
        self.conn.execute("DELETE FROM coding_modules WHERE id = ?", (module_id,))
        self.conn.commit()

    def seed_coding_modules(self, student_id: int) -> int:
        """Seed the full master catalog, once. Whether a module starts
        unlocked is the catalog's own `active` default -- see
        `CODING_MODULE_CATALOG`."""
        existing = self.list_coding_modules(student_id)
        if existing:
            return 0
        for order, (category, title, subject, description, materials, active) in enumerate(
            CODING_MODULE_CATALOG
        ):
            self.conn.execute(
                "INSERT INTO coding_modules "
                "(student_id, category, title, credit_subject, description, materials, "
                "active, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (student_id, category, title, subject, description, materials, int(active), order),
            )
        self.conn.commit()
        return len(CODING_MODULE_CATALOG)

    # -- Declaration of Intent (WA RCW 28A.200.010) ---------------------------

    def declaration_status(self, student_id: int, due_on: str) -> dict[str, Any] | None:
        return _row(
            self.conn.execute(
                "SELECT * FROM declarations_of_intent WHERE student_id = ? AND due_on = ?",
                (student_id, due_on),
            )
        )

    def mark_declaration_filed(
        self, student_id: int, due_on: str, filed_on: str | None = None
    ) -> None:
        self.conn.execute(
            "INSERT INTO declarations_of_intent (student_id, due_on, filed_on) "
            "VALUES (?, ?, ?) "
            "ON CONFLICT(student_id, due_on) DO UPDATE SET filed_on = excluded.filed_on",
            (student_id, due_on, filed_on or date.today().isoformat()),
        )
        self.conn.commit()

    def clear_declaration_filed(self, student_id: int, due_on: str) -> None:
        self.conn.execute(
            "UPDATE declarations_of_intent SET filed_on = NULL "
            "WHERE student_id = ? AND due_on = ?",
            (student_id, due_on),
        )
        self.conn.commit()

    # -- district documents -----------------------------------------------------

    def save_district_document(
        self,
        student_id: int,
        category: str,
        filename: str,
        content: bytes,
        content_type: str = "application/pdf",
    ) -> None:
        """Uploading again replaces whatever was there for this category --
        one current copy per (student, category), not a growing pile of
        every year's packet."""
        self.conn.execute(
            "INSERT INTO district_documents "
            "(student_id, category, filename, content_type, content) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(student_id, category) DO UPDATE SET "
            "filename = excluded.filename, content_type = excluded.content_type, "
            "content = excluded.content, uploaded_on = datetime('now')",
            (student_id, category, filename, content_type, content),
        )
        self.conn.commit()

    def get_district_document(self, student_id: int, category: str) -> dict[str, Any] | None:
        return _row(
            self.conn.execute(
                "SELECT * FROM district_documents WHERE student_id = ? AND category = ?",
                (student_id, category),
            )
        )

    def delete_district_document(self, student_id: int, category: str) -> None:
        self.conn.execute(
            "DELETE FROM district_documents WHERE student_id = ? AND category = ?",
            (student_id, category),
        )
        self.conn.commit()

    # -- morning routine --------------------------------------------------------

    def log_morning_routine(self, student_id: int, entry_date: str, routine_key: str) -> None:
        """One per student per day -- picking a different routine the same
        day replaces the record rather than stacking, unlike Check-In."""
        self.conn.execute(
            "INSERT INTO morning_routine_log (student_id, entry_date, routine_key) "
            "VALUES (?, ?, ?) "
            "ON CONFLICT(student_id, entry_date) DO UPDATE SET "
            "routine_key = excluded.routine_key, completed_at = datetime('now')",
            (student_id, entry_date, routine_key),
        )
        self.conn.commit()

    def morning_routine_for_date(self, student_id: int, entry_date: str) -> dict[str, Any] | None:
        return _row(
            self.conn.execute(
                "SELECT * FROM morning_routine_log WHERE student_id = ? AND entry_date = ?",
                (student_id, entry_date),
            )
        )

    # -- vocabulary review log ------------------------------------------------

    def mark_vocab_reviewed(self, student_id: int, entry_date: str) -> None:
        """His own "I'm done with words for today" signal -- one per student
        per day, same shape as log_morning_routine. Idempotent: marking it
        again the same day is a no-op, not a second row."""
        self.conn.execute(
            "INSERT OR IGNORE INTO vocab_review_log (student_id, entry_date) VALUES (?, ?)",
            (student_id, entry_date),
        )
        self.conn.commit()

    def vocab_reviewed_on(self, student_id: int, entry_date: str) -> bool:
        return (
            _row(
                self.conn.execute(
                    "SELECT 1 FROM vocab_review_log WHERE student_id = ? AND entry_date = ?",
                    (student_id, entry_date),
                )
            )
            is not None
        )

    # -- courses (grades 6-12 credit documentation) ----------------------------

    def create_course(
        self,
        student_id: int,
        title: str,
        credit_subject: str,
        start_date: str,
        end_date: str,
        grade_level: str = "",
        description: str = "",
        goals: str = "",
        outline: str = "",
        credit_value: float = 1.0,
    ) -> int:
        cur = self.conn.execute(
            "INSERT INTO courses "
            "(student_id, title, credit_subject, grade_level, description, goals, "
            " outline, credit_value, start_date, end_date) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                student_id, title, credit_subject, grade_level, description, goals,
                outline, credit_value, start_date, end_date,
            ),
        )
        self.conn.commit()
        course_id = int(cur.lastrowid)
        # A course starts already crediting the hours it obviously covers -- every
        # activity in its subject and date range that isn't already claimed by
        # another course. Otherwise a brand-new course reads 0 hours even though a
        # whole year of matching work is sitting right there, and a parent has to
        # hand-tick each one (reported: "those courses should have hours already
        # acreditted to them too"). The per-activity picker still lets them
        # un-claim anything that doesn't belong.
        self.credit_untagged_activities_to_course(course_id)
        return course_id

    def credit_untagged_activities_to_course(self, course_id: int) -> int:
        """Claim every still-untagged activity that matches this course's subject
        and date range, and return how many were newly credited. Idempotent: an
        activity already tagged to another course (or this one) is left alone, so
        running it again only ever picks up newly-logged matching hours."""
        course = _row(
            self.conn.execute(
                "SELECT credit_subject, start_date, end_date FROM courses WHERE id = ?",
                (course_id,),
            )
        )
        if not course:
            return 0
        cur = self.conn.execute(
            "UPDATE activities SET course_id = ? "
            "WHERE course_id IS NULL AND primary_subject = ? "
            "AND occurred_on BETWEEN ? AND ?",
            (course_id, course["credit_subject"], course["start_date"], course["end_date"]),
        )
        self.conn.commit()
        return int(cur.rowcount or 0)

    def _migrate_autocredit_existing_courses(self) -> None:
        """Courses now auto-credit their matching hours at creation, but a course
        made before that lands reads 0 even with a year of matching work logged.
        One time, claim each existing course's untagged matching activities, then
        flag it done so a later hand-untick of one isn't re-claimed on every open.
        Reported: "those courses should have hours already acreditted to them too."
        """
        if self.get_setting("did_course_hour_autocredit"):
            return
        try:
            ids = [
                int(r["id"]) for r in _rows(self.conn.execute("SELECT id FROM courses"))
            ]
            for course_id in ids:
                self.credit_untagged_activities_to_course(course_id)
        except sqlite3.OperationalError:
            return  # no courses table yet on a very old db -- nothing to credit
        self.set_setting("did_course_hour_autocredit", "1")

    def _backfill_completed_lesson_done_signal(self) -> None:
        """A lesson finished via the board's 'Mark done' before the fix got
        status='completed' but no metadata.student_done_on -- so its card stayed
        ⬜ and it never rolled into 'done today'. One time, stamp student_done_on
        on every completed (non-enrichment) lesson that's missing it, dated from
        its own completing activity when there is one, else its created date.
        Enrichment cards are left alone -- they complete through their own path.
        Reported: "i marked as done but theres still not green check mark ... or
        it doesnt roll up the sum for total lesson completed today."
        """
        if self.get_setting("did_backfill_done_signal"):
            return
        try:
            rows = _rows(self.conn.execute(
                "SELECT id, created_at FROM lessons "
                "WHERE status = 'completed' "
                "AND json_extract(metadata, '$.student_done_on') IS NULL "
                "AND IFNULL(json_extract(metadata, '$.enrichment'), 0) != 1"
            ))
            for row in rows:
                lid = int(row["id"])
                act = _row(self.conn.execute(
                    "SELECT occurred_on FROM activities WHERE lesson_id = ? "
                    "ORDER BY id DESC LIMIT 1",
                    (lid,),
                ))
                done_on = (
                    ((act or {}).get("occurred_on") or "")
                    or str(row.get("created_at") or "")
                    or date.today().isoformat()
                )[:10]
                self.conn.execute(
                    "UPDATE lessons SET metadata = "
                    "json_set(metadata, '$.student_done_on', ?) WHERE id = ?",
                    (done_on, lid),
                )
            self.conn.commit()
        except sqlite3.OperationalError:
            return  # a very old db without these columns -- nothing to backfill
        self.set_setting("did_backfill_done_signal", "1")

    def list_courses(self, student_id: int) -> list[dict[str, Any]]:
        return _rows(
            self.conn.execute(
                "SELECT * FROM courses WHERE student_id = ? ORDER BY start_date DESC, id DESC",
                (student_id,),
            )
        )

    def update_course(self, course_id: int, **fields: Any) -> None:
        allowed = {
            "title", "credit_subject", "grade_level", "description", "goals", "outline",
            "credit_value", "start_date", "end_date", "final_grade", "pass_fail",
            "credit_awarded", "completed_on",
        }
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return
        assignments = ", ".join(f"{k} = ?" for k in updates)
        self.conn.execute(
            f"UPDATE courses SET {assignments} WHERE id = ?",
            (*updates.values(), course_id),
        )
        self.conn.commit()

    def delete_course(self, course_id: int) -> None:
        """The activities logged toward this course aren't deleted -- the
        column's own ON DELETE SET NULL just untags them, so the hours stay
        on the compliance dashboard where they always counted."""
        self.conn.execute("DELETE FROM courses WHERE id = ?", (course_id,))
        self.conn.commit()

    def candidate_activities_for_course(
        self,
        student_id: int,
        credit_subject: str,
        start_date: str,
        end_date: str,
        course_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """Activities that could plausibly count toward this course: right
        subject, right date range, and not already claimed by a *different*
        course. Activities already tagged to this course itself are included
        too, so the picker shows the current state, not just what's still up
        for grabs."""
        return _rows(
            self.conn.execute(
                "SELECT * FROM activities WHERE student_id = ? AND primary_subject = ? "
                "AND occurred_on BETWEEN ? AND ? AND (course_id IS NULL OR course_id = ?) "
                "ORDER BY occurred_on, id",
                (student_id, credit_subject, start_date, end_date, course_id),
            )
        )

    def set_activity_course(self, activity_id: int, course_id: int | None) -> None:
        self.conn.execute(
            "UPDATE activities SET course_id = ? WHERE id = ?", (course_id, activity_id)
        )
        self.conn.commit()

    def course_activities(self, course_id: int) -> list[dict[str, Any]]:
        """Every activity tagged to this course, each carrying its full
        lesson (assignment content, assessment description, quiz result)
        when it came from one -- that lesson detail is exactly what the
        district's "assignments and assessments" and "how performance is
        assessed" requirements need, and it's already sitting in `lessons`
        rather than something this table has to duplicate."""
        activities = _rows(
            self.conn.execute(
                "SELECT * FROM activities WHERE course_id = ? ORDER BY occurred_on, id",
                (course_id,),
            )
        )
        for activity in activities:
            activity["lesson"] = (
                self.get_lesson(activity["lesson_id"]) if activity["lesson_id"] else None
            )
        return activities

    def course_minutes(self, course_id: int) -> int:
        row = self.conn.execute(
            "SELECT COALESCE(SUM(minutes), 0) AS total FROM activities WHERE course_id = ?",
            (course_id,),
        ).fetchone()
        return int(row["total"])

    def untagged_subject_minutes(self, student_id: int, start: str, end: str) -> dict[str, int]:
        """Total minutes per subject, this date range, not yet claimed by any
        course -- the raw material the Courses page nudges from: "this
        subject has enough hours sitting around to be worth turning into a
        course.\""""
        rows = self.conn.execute(
            "SELECT primary_subject, SUM(minutes) AS total FROM activities "
            "WHERE student_id = ? AND course_id IS NULL "
            "AND occurred_on BETWEEN ? AND ? GROUP BY primary_subject",
            (student_id, start, end),
        ).fetchall()
        return {row["primary_subject"]: int(row["total"]) for row in rows}

    # -- school-year helper ---------------------------------------------------

    def school_year_bounds(self, on: date | None = None) -> tuple[str, str]:
        """Inclusive (start, end) ISO dates of the school year containing `on`."""
        on = on or date.today()
        raw = self.get_setting("school_year_start") or "09-01"
        try:
            month, day = (int(part) for part in raw.split("-"))
        except (ValueError, AttributeError):
            month, day = 9, 1
        start_year = on.year if (on.month, on.day) >= (month, day) else on.year - 1
        start = date(start_year, month, day)
        end = date(start_year + 1, month, day) - timedelta(days=1)
        return start.isoformat(), end.isoformat()

    def school_year_midpoint(self, on: date | None = None) -> date:
        """Halfway between this school year's bounds -- the default nudge
        point for switching from a first-half book to a second-half one.
        Shifts automatically if school_year_start changes (e.g. starting a
        week early); it's only a default, since promote_upcoming_book can
        switch books early or late any time regardless of this date."""
        start, end = self.school_year_bounds(on)
        start_date = date.fromisoformat(start)
        end_date = date.fromisoformat(end)
        return start_date + (end_date - start_date) / 2

    def close(self) -> None:
        self.conn.close()
