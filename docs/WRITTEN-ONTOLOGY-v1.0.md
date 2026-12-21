# Written Ontology v1.0

**Design baseline for the pilot · Terms, evidence, claims and feedback**

Written uses a small shared vocabulary to describe what a person cares about and what they have experienced. Keep the term simple. Keep the detail in the evidence. Ask the fewest questions that resolve meaningful uncertainty, then use the answers to learn where greater specificity helps.

This is the reference for the agreed design. The [grammarbook](GRAMMARBOOK.md) and migrations still describe the software contract. The full relationship vocabulary and its learned weights are the next design step. The rules below preserve the relationship decisions already made.

## Contents

- [How to read a profile](#how-to-read-a-profile) · [10 term types](#10-term-types) · [28 domains](#28-domains)
- [Person](#person) · [Group](#group) · [Organization](#organization) · [Work](#work) · [Activity](#activity)
- [Concept](#concept) · [Object](#object) · [Place](#place) · [Event](#event) · [Character](#character)
- [Evidence and inference](#evidence-and-inference) · [Questions and feedback](#questions-and-feedback) · [Version boundary](#version-boundary)

## How to read a profile

Consider a fictional user with a booking for a ceramics class, five photographs of the same session and a later search for studio memberships.

| Layer | What it records | Example |
|---|---|---|
| Evidence | A permitted observation with a stable ID, source, action, time and context | A class booking, five photographs, a search |
| Episode | The underlying occasion or decision, shared across records | One class, then a separate search |
| Term | A reusable identity with a stable ID, name, aliases, type and domains | Pottery, an Activity |
| Relationship | The meaning of a link between a user and a term, or between terms | Tried pottery, enjoys pottery |
| Claim | One proposition about one person, with evidence, uncertainty and provenance | They may have tried pottery. Enjoyment is still unresolved. |
| Question | A useful opportunity to resolve a claim | “Have you ever tried pottery?” |
| Answer | The person's judgment on exactly what was asked | True confirms trying it. Enjoyment can still warrant a follow-up. |

**Occam’s razor.** Add a distinction when it changes what someone could meaningfully confirm, correct, search for or discuss. An attribute describes an existing identity. A subtype groups identities within a type. A domain describes the subject area. A relationship preserves how identities connect. A private detail can remain useful without becoming a shared term.

**Active learning.** Control the structure and keep discovery open. Unfamiliar terms can be valid. Evidence determines whether a term is relevant to a person. Question selection determines whether asking is useful. Feedback on one of those decisions has a specific meaning and should retain it.

Use a single identity across languages, aliases and spelling variants when the referent is the same. Keep the original wording for review. Separate meanings can share a name. Link distinct identities when both matter independently. Give an existing term a role or a contextual detail before inventing a compound term.

## 10 term types

| Type | What belongs here | Where detail goes |
|---|---|---|
| [Person](#person) | A real public-facing individual | Roles and their specializations |
| [Group](#group) | An identifiable collective | Members, subgroups and periods of participation |
| [Organization](#organization) | A business, brand, platform or institution | Functions, field and related entities |
| [Work](#work) | A recognizable creation, series or franchise | Medium, editions, performances and installments |
| [Activity](#activity) | Something a person can do | Action, object, context, experience and preference |
| [Concept](#concept) | A field of knowledge, taste, cultural category or idea | Categorical parents, domains and thematic links |
| [Object](#object) | A recognizable thing, organism, tool or asset | Model, particular item, use and ownership |
| [Place](#place) | A meaningful geographical identity or destination | Locations, stops and trip history |
| [Event](#event) | A recognizable recurring public event | Editions, dates and attendance records |
| [Character](#character) | A publicly recognizable fictional individual or collective | Portrayals, associated Works and domains |

A person using Written is the private subject of claims. Friends, relatives, pets and personal occasions do not become shared identities through an import.

## 28 domains

A term can belong to more than one domain. Preserve the context in which each domain is supported. A domain is useful for discovery, organization and ranking even when it would make a poor question.

| # | Domain | # | Domain |
|---|---|---|---|
| 01 | Music | 15 | Design & architecture |
| 02 | Film & television | 16 | Crafts & collecting |
| 03 | Digital media | 17 | Science & mathematics |
| 04 | Literature | 18 | Technology & engineering |
| 05 | Games | 19 | History & archaeology |
| 06 | Visual arts | 20 | Philosophy & religion |
| 07 | Performing arts | 21 | Society & politics |
| 08 | Sports | 22 | Business & finance |
| 09 | Fitness & wellness | 23 | Languages & cultures |
| 10 | Food & drink | 24 | Vehicles & transportation |
| 11 | Travel & geography | 25 | Home & gardening |
| 12 | Nature & outdoors | 26 | Education & career |
| 13 | Animals & pets | 27 | Social life & community |
| 14 | Fashion & beauty | 28 | Lifestyle & routines |

## Person

Include public-facing individuals, including niche creators and people working under a pseudonym. Exclude private acquaintances. One individual can have several roles. Attribute each observation to the role it supports. A person’s interest in an actor's films tells us little about their interest in the same individual's political career.

### The 74 roles

The last column gives the **deepest automatic specialization**. Use one dimension per role, with multiple values when independently supported. Leave it empty when unknown. A dash means the role alone is sufficient. More granular facts stay available as evidence. Derive overall interest in the person from the supported role-specific interests.

| # | Role | Specialization ceiling |
|---|---|---|
| 01 | Singer | Genre |
| 02 | Rapper | Genre |
| 03 | Instrumentalist | Instrument |
| 04 | Composer | Genre |
| 05 | Songwriter | Genre |
| 06 | Lyricist | Genre |
| 07 | Music producer | Genre |
| 08 | Conductor | Genre |
| 09 | DJ | Genre |
| 10 | Actor | Medium |
| 11 | Voice actor | Medium |
| 12 | Director | Genre |
| 13 | Screenwriter | Genre |
| 14 | Film/TV producer | Genre |
| 15 | Showrunner | Genre |
| 16 | Cinematographer | — |
| 17 | Animator | Medium |
| 18 | Host/Presenter | Program category |
| 19 | TV personality | — |
| 20 | Choreographer | Dance genre |
| 21 | Film editor | — |
| 22 | Content creator | Subject |
| 23 | Streamer | Subject, including a particular game |
| 24 | Commentator | Subject |
| 25 | Critic/Reviewer | Subject |
| 26 | Educator | Subject |
| 27 | Influencer | Subject |
| 28 | Podcaster | Subject |
| 29 | Author | Literary genre |
| 30 | Poet | Tradition |
| 31 | Playwright | Genre |
| 32 | Manga/Comic creator | Genre |
| 33 | Illustrator | Illustration category |
| 34 | Translator | Language |
| 35 | Literary editor | — |
| 36 | Journalist | Subject |
| 37 | Game designer | Mobile or console |
| 38 | Game director | Mobile or console |
| 39 | Game developer | Mobile or console |
| 40 | Game producer | — |
| 41 | Athlete | Sport or competitive activity |
| 42 | Coach | Sport or activity |
| 43 | Fitness instructor | Sport or activity |
| 44 | Referee/Official | Sport or activity |
| 45 | Visual artist | Medium |
| 46 | Dancer | Dance genre |
| 47 | Comedian | Format |
| 48 | Magician | — |
| 49 | Performance artist | — |
| 50 | Art curator | Art category |
| 51 | Chef/Baker | Culinary specialty |
| 52 | Bartender/Sommelier | Beverage |
| 53 | Entrepreneur | Industry |
| 54 | Executive | Industry |
| 55 | Investor/Analyst/Consultant | Industry |
| 56 | Researcher/Scholar | Academic discipline |
| 57 | Philosopher | School |
| 58 | Inventor | Technology field |
| 59 | Engineer | Engineering discipline |
| 60 | Medical professional | Specialty |
| 61 | Politician/Diplomat | Jurisdiction |
| 62 | Monarch/Royal figure | Kingdom or dynasty |
| 63 | Military leader | Historical conflict |
| 64 | Activist | Cause |
| 65 | Legal professional | Legal field |
| 66 | Designer | Design discipline |
| 67 | Stylist | Styling area |
| 68 | Model | — |
| 69 | Religious/Spiritual figure | Tradition |
| 70 | Explorer/Adventurer | Exploration activity |
| 71 | Artisan/Craftsperson | Craft |
| 72 | Philanthropist | Cause |
| 73 | Socialite | — |
| 74 | Historical figure | Era, as a fallback |

### Consolidation decisions

- An athlete specializes by sport, including esports and competitive games. Position, tactics, equipment, lineup and performance statistics stay in context. An instrumentalist specializes by instrument. Game platform specialization stops at mobile or console. Leave unsupported classifications open, including PC-only cases.
- Educator includes science communicators. Author includes essayists. Visual artist includes photographers and sculptors. Executive covers sports executives. Designer covers architecture and other design disciplines. Stylist includes fashion, makeup and hair.
- Researcher/Scholar covers academic disciplines such as history and economics. Represent revolutionaries through Activist, Military leader or both according to their actions. Use Historical figure when no more informative role fits.
- Stunt performer, wellness practitioner, restaurateur and beverage producer have no separate roles. A specialization such as school or tradition can remain descriptive even when the corresponding Concept subtype is absent.

## Group

Require a recognizable collective identity independent of its membership list. A fandom, audience, arbitrary set of collaborators or people who share a trait does not qualify. A creator collective can qualify under an existing subtype when it has its own shared identity.

| Subtype | Boundary |
|---|---|
| Musical group | The act as a whole, including bands and duos |
| Performing ensemble | A recognizable ensemble performing together |
| Comedy troupe | A collective comedy identity |
| Creative partnership | Joint creative identity beyond occasional collaboration |
| Competitive team | Club, national, esports and other competitive teams, distinguished by sport or game |
| Movement/School | A movement with an identifiable collective, linked to its underlying ideas where useful |
| Public family/Dynasty | A publicly recognizable family or dynasty with a collective identity |

Use the membership associated with the relevant Work or Event first. Fall back to the relevant historical period. Keep uncertain membership unresolved. The organization operating a team can have a separate linked Organization identity. Fictional collectives follow Character rules.

Group, member, subgroup and organization interests are independently supported. Transfer can vary by subtype. Start with moderate support from subgroup to parent group and weak support in reverse. Neither direction creates confirmation. For the limited musical-group detail rule, see [inherited details](#inherited-details). Interest in a movement and self-identification with it remain separate. Self-identification requires the person's own statement.

## Organization

Classify by institutional function. One entity may perform multiple functions. Where the public identity is the same, keep one term. Distinguish a brand, parent company, operating institution, collective, venue or recurring event when each has its own meaningful identity.

| Subtype | Specialization and boundary |
|---|---|
| Company | Industry. Includes retailers, manufacturers and publishers. |
| Brand | Industry. Link a distinct brand to its parent company. |
| Platform | Industry. Using the service and caring about the platform are different claims. |
| Academic institution | Academic field. Consolidate educational and research institutions here. |
| Public institution | Institutional field. Includes governmental and intergovernmental bodies. |
| Political party | No additional specialization required. |
| Nonprofit organization | Cause or field. Consolidate nonprofit functions here. |

A physical branch belongs under Place. A branded product is evidence about an Object and may support a separate brand claim. For initial attribution of interest, give design more weight than manufacturing, followed by publishing or production and then distribution or hosting. These are qualitative starting priorities. Credit alone cannot establish preference. Learn their relative influence from feedback.

## Work

Use the identity people recognize across media. Record medium as an attribute. The six subtypes describe the creation.

| Subtype | Specialization | Boundary |
|---|---|---|
| Musical composition | Genre | One identity across recordings and performances |
| Album | — | Consolidate editions and start with low importance |
| Narrative work | Genre | Includes stories, series and their adaptations |
| Nonfiction work | Subject | Recognizable standalone nonfiction |
| Entertainment program | Subject | Program identity across its episodes and seasons |
| Interactive work | Mobile or console | Consolidate versions and installments of the same game series |

- Store performers, recording, arrangement, edition and ordinary movements or excerpts as evidence or performance records. An independently recognizable composition can have its own Work linked to the larger one.
- Consolidate adaptations, sequels and installments of the same Work, including entries with different storylines. Preserve the exact item and action. Reading the book gives no proof of watching its adaptation.
- Keep independently recognizable spin-offs separate and link them through the shared universe. A franchise is itself a Work. Use a part–whole link where both the franchise and a component have independent identities. Avoid creating another term for the same series under its franchise name.
- Individual posts, articles, academic papers and individual videos, including independently produced YouTube documentaries, stay as evidence. They can support creators, Works or subjects. A recurring program or an established film can have its own identity apart from a particular upload.
- Ask at the recognizable Work or franchise level and preserve the action, such as watched, read or played. Avoid episode, season, installment and edition questions.

## Activity

Keep one term for the practice. Watching, trying, practicing, competing, teaching and liking it can each carry different evidence and confidence. A single attempt can be a valuable experience. It need not imply an ongoing hobby.

Group activities by shared motivation, practical overlap and meaningful conversation. Use the simplest useful parent. Leave out intermediate folders whose only purpose is classification. A parent can organize activities without ever becoming a profile claim. Keep distinct activities visible beneath it when the difference matters.

### Activity families and boundaries

The ten sections below organize the decisions. They do not add a second set of domains. The named parents are the starting structure. Examples of children and independent activities illustrate the boundaries and leave room for discovery.

| Area | Shared parents to keep | What stays independent or in evidence |
|---|---|---|
| 1. Sports | **Snow sports** includes skiing and snowboarding. **Cue sports** includes pool, snooker and carom billiards. **Martial arts** includes judo, karate and other disciplines. | Mainstream sports such as football, basketball and lacrosse stand independently. Keep ordinary variants within the sport. Street basketball stays under basketball. Canoeing, kayaking, paddleboarding, scuba diving and freediving stand independently. Omit paddlesports and underwater diving as parents. |
| 2. Fitness and movement | **Strength training** includes weight training, powerlifting, Olympic lifting, bodybuilding, calisthenics and strongman. **Track and field** includes sprints, hurdles, jumps, throws and race walking. **Gymnastics** includes artistic, rhythmic, acrobatic and trampoline disciplines. | Running, cycling, CrossFit and HYROX retain their own identities. Preserve the difference between training for a competition, competing and enjoying the activity. |
| 3. Outdoors and adventure | **Climbing**, **Equestrian sports**, **Motorsports**, **Wildlife watching** | Keep hiking, camping, fishing, foraging, sailing and off-roading recognizable. Horseback riding can be named directly. Preserve trekking or backpacking context. Omit generic outdoors and aerial sports umbrellas. |
| 4. Music and performance | **Playing musical instruments**, **Singing**, **Dancing**, **Acting**, **Music creation**, **Music production**, **Comedy performance** | Link each instrument directly without intermediate instrument families. Keep karaoke, rapping, beatboxing, DJing, conducting, choreography, musical theatre and magic recognizable. Omit the circus arts umbrella. |
| 5. Visual arts and crafts | **Drawing**, **Painting**, **Photography**, **Woodworking**, **Jewelry making** | Watercolor can be a meaningful child. Retain the depicted subject as context. Knitting, crochet and related activities stand independently. Omit fiber arts, paper crafts and design as activity umbrellas. |
| 6. Games and collecting | **Video gaming**, **Board gaming**, **Model building**, **Collecting** | Poker and trading card games are independent competitive activities. Chess, Go, mahjong and specific puzzles can stand on their own. Named game titles are Works. Omit general card gaming, puzzle solving and role-playing umbrellas. |
| 7. Food and home | **Cooking**, **Baking**, **Coffee preparation**, **Gardening**, **Home improvement** | Merge cooking variants into Cooking and baking variants into Baking. Preserve cuisine, dish and technique in links or evidence. Keep wine tasting, bar hopping and café hopping. Omit dining out and other beverage tasting categories. Pet training can stand independently. |
| 8. Learning and making | **Reading**, **Writing**, **Language learning**, **Programming** | Learning different languages yields distinct children under Language learning. Keep journaling, debate, genealogy and building robots available as independent activities. Coursework and work assignments require context. |
| 9. Travel and entertainment | Organize travel by **destination and motivation**. Group museum and gallery visiting together. Keep **genre-specific concertgoing** and **sport-specific live attendance**. | See the travel and performance decisions below. |
| 10. Social and community life | **Hosting** includes organizing dinners, gatherings, group trips and game nights. **Volunteering/Fundraising** is one activity. **Charitable giving** and **Activism** are separate. | Clubbing and attending large parties are distinct. Specialize activism by Cause. Retain meditation, tarot reading and astrology. Record religion as a Concept. Omit a second generic religious practice Activity. |

**Activities involving objects.** Reuse the instrument or other Object. Playing an instrument and collecting that instrument are independent propositions. A general interest in collecting and collecting a particular kind of object also have independent scores. Create combinations only where evidence supports them. Preserve recognizable names for display and search.

**Travel.** Travel itself is an organizing category. Prefer the destination or a distinctive travel style over generic travel or sightseeing questions. Retain backpacking, solo travel, road trips, cruises, luxury travel, beach vacations, recreational train travel, resort travel and visiting national parks. Use the itinerary to distinguish backpacking as travel from hiking with equipment.

**Live entertainment.** A classical concert, a pop concert, a rave and a music festival can represent different motivations. Keep genre-specific concerts, raving, music festival attendance, plays, musicals, opera, dance performances and live comedy. Dance performances cover ballet and contemporary dance. Preserve the distinction between attending a particular sport live, playing it, watching it on a screen and supporting a team.

**Destinations and recurring events.** Keep film festival attendance. Drop ordinary cinema and IMAX screenings as activities. For fan conventions and cultural festivals, ask about the specific recurring Event when identifiable. Preserve individual editions. Fashion shows and industry exhibitions stay evidence. Visiting theme parks and water parks can be an activity alongside the specific destination. For zoos, aquariums and botanical gardens, start with the visit. Repeated deliberate exploration can justify an activity of its own.

**Social questions.** Ask directly about enjoying large parties and hosting when unknown, even with sparse digital evidence. A negative answer about large parties tells us little about small gatherings. Avoid broad personality tests. No generic “outgoing” claim follows from these answers.

## Concept

Use an established, recognizable subject someone could meaningfully care about. A Concept may belong directly to one or more domains. It may have zero, one or several applicable subtypes. A single Interest relationship covers curiosity and affinity. Preserve differences in supporting actions and context.

| Ordinary subtype | How to use it |
|---|---|
| Genre | A recognized family of works or media. Keep it distinct from Style. |
| Style | An identifiable aesthetic or approach that may cross genres or domains. |
| Discipline | The meaningful field of study. Preserve precise topics as supporting details by default. |
| Culture | Start with a national parent where appropriate. Regional and ethnic cultures can be children with several legitimate parents. Avoid forcing a single national assignment. |
| Subculture | A recognizable subculture. Omit generational and meme categories. |
| Language | Independent identity with links to relevant cultures. Learning it is an Activity. |
| Cuisine | National and regional cuisines can form a parent and child. Dishes and ingredients can remain Objects. |
| Religion | Use commonly recognized religious categories at broad granularity. Link relevant cultures. Distinguish interest from a person's own identification. |
| Cause | A subject someone may care about. Acting on it is a separate Activity. |

**Two conditional cases.** Era starts as an attribute. Explicit interest in the era itself or convincing support across domains can justify an independent Concept. Theme stays internal until substantial evidence across multiple independent Works supports the theme itself. Many episodes of one Work do not establish that breadth.

**Consolidations.** Omit Topic, Lifestyle, Tradition, Ideology and Movement/School of thought as separate Concept subtypes. An identifiable collective can still be a Group. Tradition can be a role attribute. A domain such as Lifestyle & routines remains useful for organization.

### Naming and specificity

- Aim for at most **three English words** in the canonical Concept label. Allow an established longer name with sufficient support when shortening would change the meaning. Preserve other languages, aliases and original source names. This default does not truncate proper names or evidence.
- Separate three decisions. Does the subject have a coherent identity? Does the person's evidence distinguish it? Would a question about it add useful information?
- Prefer the most informative parent that the evidence supports. Keep a legitimate niche child available even if it is unfamiliar. A narrow combination of subject, time, technique and setting needs particularly strong evidence that the combination itself matters.
- For example, occasional images of buildings can support a trip. A pattern of seeking architectural analysis across destinations may support architecture. A description of the camera angle alone says little about interest in cinematography.
- Keep domain-specific support separate. Estimate an overarching interest from genuinely complementary evidence, accounting for correlated sources. Broad labels common to nearly everyone have little question value. Learn uncertain boundaries from feedback.

### Parents and associations

A parent states what kind of thing the child is. A theme, credit, co-occurrence, shared audience, geographical link or likely motivation can connect terms without making either a parent. Learn these associations separately.

1. Allow multiple genuine categorical parents. Check proposed parent links in an independent contextual pass. Keep uncertain links provisional, evaluate them privately and prevent them from affecting visible claims or questions.
2. Give each accepted edge its own learned weight. A child can support each categorical ancestor. Preserve the original evidence IDs through every path. Count the same underlying decision once at each destination, even through several parents.
3. A parent confirmation alone supplies no new child evidence. Specific supported details can inherit internal status only under the [limited rules below](#inherited-details). Siblings receive no automatic confirmation.
4. Rejecting a child removes its support for the parent. Repeated rejections of distinct children can become learned evidence against the parent. One rejection cannot veto the parent or its other children. Neutral provides no negative truth label.
5. Learn which level to ask about from independently answered parent and child questions. In selected comparisons, vary order and allow a child even after a parent rejection. Both being true establishes compatibility. It leaves the preferred level of description unresolved.

### Discovery, promotion and correction

This admission rule governs **new shared Concepts**. Do not extend the two-person threshold to every named entity, private claim or question.

| Stage | Decision |
|---|---|
| Discover | First propose subjects independently of the candidate list. Then allow matching assisted by the shared or provisional vocabulary. Record the discovery route for each user. |
| Resolve | Use multilingual semantic similarity to find possible equivalents. Use context to distinguish synonyms, homonyms, related subjects and broader or narrower terms. Similarity alone cannot merge them. |
| Keep provisional | A new subject can be useful to its first user immediately. Keep their evidence private. Evidence for one person cannot support another person's claim. |
| Promote | In the pilot, require **two distinct users**, each with their own supporting evidence and an explicit confirmation of the same interest. Either discovery route counts equally. Count each person once. Inherited details and automatic inferences contribute no votes. |
| Recalibrate | Use rejections to learn when the evidence is misleading. They do not cancel other people's qualifying confirmations or impose an additional popularity test. |
| Reverse | Record the threshold at promotion. If corrections or withdrawals take valid support below that original threshold, return the term to provisional status. A later increase in the admission threshold has no retroactive effect. Preserve private claims. |
| Merge or split | Keep the source IDs, evidence, aliases and mapping history. Verify proposed identity changes independently. Preserve past answers only when their meaning remains clear. Restore unresolved judgments to review rather than duplicating them across possible meanings. Recount distinct qualifying users after the change. |

## Object

Prefer a general recognizable object over a model, product listing or individual possession. Use one primary functional subtype for a classified object. Additional uses belong in relationships. A brand is an Organization. Collecting is an Activity. Either can relate to the same Object.

| Primary subtype | Boundary |
|---|---|
| Asset | Financial and digital assets, including cryptocurrency and NFTs. Independently recognizable assets such as gold and Bitcoin can be terms. Specific financial products and individual NFTs stay evidence. |
| Animal | Reusable species or animal identity. Keep individual pets private. |
| Plant | A recognizable plant or plant kind. |
| Food | Ingredients and dishes. Cuisine belongs to Concept. |
| Beverage | Recognizable drinks. Drinking, preparing and tasting remain distinct. |
| Musical instrument | The instrument kind. Preserve maker, model and the individual instrument in context. |
| Physical tool/equipment | Tools and gear for meaningful uses. Purchases retain the acquisition context. |
| Digital tool | Independently meaningful digital tools. Ordinary virtual possessions stay evidence. |
| Clothing | Garments under Clothing & Accessories. |
| Footwear | Footwear under Clothing & Accessories. |
| Accessories | Includes bags, watches and jewelry under Clothing & Accessories. |
| Electronic device | General device kind. Preserve product details in evidence. |
| Vehicle | General vehicle kind. Preserve make, model and individual vehicle in evidence. |

**Clothing & Accessories** is the umbrella for three subtypes. Collectible, household item, personal care product, health product, material, toy and a catch-all Other are excluded as subtypes. **Figurine** survives as an Object term. Its subtype was left open. Retain the term without creating a toy category or forcing an unrelated classification.

### Pets

A person qualifies as a pet owner through substantial ongoing responsibility. Legal title, cohabitation and incidental care alone cannot settle ownership. Ask about current ownership when unresolved, including when no source covers it.

Keep a private record per distinguishable pet. When individuals cannot be reliably distinguished, keep species-level evidence and leave the number of pets unknown.

| Detail | What to preserve |
|---|---|
| Species and breed | Species links to Animal. Breed is searchable. Allow mixed and unknown. |
| Acquisition | Purchased, adopted through an organization, personally rescued, rehomed, gifted, inherited, born into the household or unknown. Prioritize purchase, adoption and rescue distinctions when asking. |
| History | Dates or duration when known. Preserve current, former, deceased or unknown status. Earlier photos alone cannot establish continued ownership, death or rehoming. |
| Living arrangement | Lives together, part-time, elsewhere or unknown. Prioritize this when useful for a follow-up. |
| Caregiving | Primary, shared, occasional or unknown. Distinguish caregiving from living together. |
| Personal preference | Ownership, liking the species and willingness to live with it are independent. Obtain willingness directly. |

## Place

A Place represents a meaningful geographical identity or destination. Precise coordinates, addresses, individual stops and administrative layers can remain private evidence. Keep one term per destination and link each trip to it through a private episode. Repeated trips enrich the claim without creating duplicate Places.

| Subtype | Scope |
|---|---|
| Country | A meaningful country-level destination |
| Region | A recognizable region with a destination identity |
| City | The usual level for a visit question |
| Natural destination | A recognizable natural site or landscape |
| Attraction | A landmark or destination meaningful in its own right |
| Establishment | A particular venue or branch with meaningful evidence of deliberate preference or a distinctive experience |

Use **Visited** and **Lived in** as the two Place relationships. Preserve current, former or unknown status for residence. Keep work, family, study, childhood, purpose and aspirations in context. Require explicit support for residence. A place appearing frequently in a record does not establish a home.

- Group the itinerary before asking. Use the fewest questions needed to resolve the trip. Retain supported destinations internally, with their evidence. Give a specific place its own question only when the destination or experience is independently distinctive.
- A booking can justify asking about a visit. Weigh time spent, location, surrounding itinerary and activities to distinguish transit from an actual visit. Learn this boundary from corrections. Nearby landmarks and destinations alone cannot establish a city visit.
- A branch can link to its Organization. An event venue can link to an Event. A visit does not automatically establish preference for the brand or attendance at the event.

## Event

An Event term requires **public identity and recurrence**. Limit subtypes to **Festival**, **Convention** and **Competition**. Keep annual editions, dates, venues, lineups and individual attendance records beneath that identity. Merge geographical editions unless they have both their own recognizable identity and their own audience.

- Use separate **Attendance**, **Participation** and **Interest** claims. A single attendance can be a meaningful experience. Recurrence of the event says nothing by itself about recurrence for the user.
- An organizing body can have a separate Organization identity. A sport or practice can have a separate Activity identity. Establish directly supported links immediately. Learn indirect associations, such as an attendee's possible interest in performers, from feedback.
- Keep awards ceremonies, industry exhibitions, ordinary concerts, one-off occasions, personal milestones, outings and private trips in evidence. The internal ID grouping an occurrence works for all these cases. It never creates a public Event term.

## Character

Include recognizable fictional individuals and fictional collectives from public Works. Exclude private or personal characters. Use **no subtypes**. Link directly to the associated Works and relevant domains.

Merge names, aliases, costumes, portrayals and adaptations wherever they refer to the same character. Split only when distinct identities can be defended independently. The performer remains a separate Person.

**No Character ambiguity cards in the pilot.** Keep supported interests available for full review. An established Character interest automatically supplies a derived interest in the associated Work or franchise. Record the link and its evidence. A mere appearance cannot establish Character interest. The derived interest gives no explicit Work vote and no proof of watching, reading or playing.

## Evidence and inference

### What each observation preserves

| Field | Meaning |
|---|---|
| Evidence ID | A stable reference that can be followed from the claim back to the permitted observation |
| Source and action | The originating service and what actually happened, with the original action intact |
| Time | Date or range, precision and unknowns where appropriate |
| Episode or decision ID | Records that share one underlying choice, project, outing or acquisition |
| Permitted context | The smallest useful excerpt, metadata or description that explains the observation |
| Provenance | What the user reported, what was observed and what a model suggested, with the distinctions preserved |

Keep each person's data separate. Apply existing source permissions and exclusions. Exclude hidden photos and ineligible connections. Keep synthetic data separate from real profiles. Validate evidence references against the exact input supplied to the model. Reject unsupported claims and citations. Retain traceability through summaries, merges and reranking.

Ignore exact duplicates for scoring while preserving source references. Link different photographs from an outing to the same episode. Keep distinct details from those photographs. Repeated independent engagement adds support with diminishing returns. Weight recent evidence more initially and learn temporal effects from corrections. Keep past experiences even when they no longer describe a current habit. Missing coverage means unknown.

### Interpreting actions

| Source or action | What changes the interpretation |
|---|---|
| Music | Use title, artist, composer, performer, album, representative genre, origin, language and era. Distinguish cultural origin from lyric language. Composer can be especially informative in classical music and performer in contemporary music. Individual pieces and recordings can explain an artist claim. |
| Video and social media | Read titles and context across languages. Distinguish creators from companies and repost channels. Search, subscribe, follow, save, watch and passive exposure each convey different information. A production feature can be incidental to the subject. |
| Photos and screenshots | Use permitted visual detail, metadata and location. Preserve text from screenshots and distinguish capturing something from personally doing it. Repeated views of the same scene supply complementary details within one episode. |
| Shopping | A purchase shows acquisition. Account for gifts, household needs and necessity. Specialist gear can justify a participation question. Use, mastery and enjoyment require separate support. |
| Calendars and tickets | Preserve what was entered, booked or scheduled. A meaningful ticket can support a tentative experience. Check itinerary, attendance evidence and corrections. Leave opaque shorthand unresolved. |
| Activity and learning records | Distinguish logged participation, lessons and practice from mere access. A missing activity record leaves coverage unknown. |
| Conversation reports | Separate explicit self-report, observed conversational behavior, plans, hypotheticals and the reporting model's interpretation. Preserve concrete support and counterexamples. Work frequency can reflect obligation. A generated description alone is not a direct user statement. |

These are ways to interpret evidence. They do not restrict discovery to prescribed topics or imply that every source is available. A rare, diagnostic connection can be more informative than a popular item with many plausible explanations.

### Six dimensions for indirect support

Use low, medium, high or unknown as evidence descriptions. Do not replace unknown with low. Preserve the strongest alternative explanation alongside the proposed claim.

| Dimension | Question for the evaluator |
|---|---|
| Specificity | Would someone with little interest be likely to do the same thing? |
| Independence | How many genuinely separate choices remain after grouping duplicates and shared motives? |
| Commitment | How much voluntary effort, time or expense went toward this subject? |
| Persistence | Does the behavior recur across independently dated periods? |
| Diversity | Are there different forms of engagement, possibly across services? |
| Rival explanation | Could work, necessity, a gift, convenience, an algorithm or a different interest explain the evidence? |

Strong indirect support can come from a highly diagnostic action or complementary choices that survive the main alternative explanation. Moderate support makes a specific proposition worth checking. Weak contextual support can remain available for later corroboration. A single distinctive observation can justify a tentative question. No universal count threshold or numerical weighting has been fixed.

### Four decisions from evidence to questions

1. **Generate** potentially meaningful propositions from observed actions and context. Look across sources for complementary evidence even with little literal overlap. Record the exact evidence and how each source contributes.
2. **Qualify** the identity, the action and the evidential support separately. Preserve meaningful sparse experiences. Merge equivalent claims, keep useful detail and record why weaker alternatives stayed internal or were rejected.
3. **Rank** the qualified claims. Keep confidence in the interpretation, importance to the person and value of asking separate. Repetition from one prolific source should leave space for distinctive signals elsewhere. Preserve independent choices, dates, conflicts and source contributions.
4. **Choose questions** across the complete eligible inventory available at that point. Apply the same policy to early cards, later batches and refreshed decks. A valuable internal claim may never need a card.

## Questions and feedback

A card resolves one clear proposition. Use concrete actions, experiences and recognizable preferences. Avoid self-analysis, technical descriptions of incidental features, work procedures, ordinary necessities and questions about individual feed items. A person's answer applies to the meaning of the question, across translations, wording changes, reimports and model versions.

### What to ask

| Situation | Default | When a follow-up helps |
|---|---|---|
| Activity | Ask whether they have tried it when participation is uncertain. | Ask if they enjoy it after a Yes when that adds information. Passive viewing alone cannot settle participation. |
| Music | Start with supported genres. | Ask about an independently supported group or solo artist after any applicable genre is confirmed. An act with no evidenced genre can stand alone. A member's separate solo work requires its own evidence. |
| Cuisine | Ask about the meaningful cuisine. | Preserve dishes internally. Cooking that cuisine is a distinct action. |
| Field or specialty | Start with the meaningful discipline or broad subject. | Ask a narrower question when it has strong distinguishing evidence and would change what is known. Selected learning comparisons can test both levels independently. |
| Work | Ask whether they watched, played or read the recognizable Work. | Preserve installment, episode, version and medium in evidence. |
| Place | Usually ask about the city, once for the trip. | Ask only about an independently distinctive destination if it adds information. |
| Recurring public event | Ask about the specific named event. | Preserve editions and distinguish participating from attending. A generic convention question loses the most useful information. |
| Character | Keep internal. | No swipe question. |
| Direct questions with limited coverage | Current pet ownership, enjoying large parties and hosting can be asked directly. | Preserve the response as supplied by the user. Never invent supporting observations to justify the question. |

Start the pilot by checking useful claims across confidence levels, including ones that look obvious. The aim is to learn when a question can safely be omitted. Keep the deck selective. Sample informative disagreements and retain occasional checks as confidence improves. No confidence score becomes a user answer.

### Inherited details

The following narrow cases let Written retain the detail of an already supported claim while avoiding a redundant question.

| Explicit confirmation | Existing supported detail eligible for internal inheritance |
|---|---|
| Visit to a city | Specific stops linked to that trip |
| Interest in a cuisine | Dishes supported within that cuisine |
| Interest in a musical group | Supported member or favorite-member claims tied to that group |
| Interest in a discipline | Supported topics within that discipline |

Record the parent answer, child evidence and derivation. Never fill in an entire roster, menu, itinerary or field. Keep a direct correction authoritative. Inheritance cannot create a separate explicit answer, new evidence, additional independent support or a training vote. Recompute it if the parent answer, link or supporting evidence changes. A genre Yes leaves the artist question open.

### What feedback means

Tie each shown question to the user's exact proposition, any qualifiers that change its meaning, the wording shown, contributing evidence IDs, independent episodes, and the model, ontology and selection versions. Preserve the answer and correction history. Treat wording changes as the same question only when the proposition is unchanged.

| User action | Personal effect | Learning signal |
|---|---|---|
| True | Confirm exactly the claim asked | Positive label for that proposition. An experience confirms the experience alone. |
| False | Reject exactly the claim asked | Negative label for that proposition. A useful question can receive False. |
| I don’t care | Retire the question for this person | Relevance signal, with truth unresolved |
| No answer or interruption | Leave unresolved | No label |
| Correct or withdraw | Supersede or remove the prior judgment. Revisit dependent details and follow-ups. | Replace or withdraw the prior vote. Preserve history without counting it twice. |
| Add a missing claim | Record a user-supplied claim with its own provenance | Evidence of a recall gap. Keep separate from blind discovery and from any invented source citation. |
| Hide or restore | Change visibility and retain the underlying truth judgment | No truth or relevance vote. Keep hidden content out of learning while hidden. |

Keep the complete claim review available after the swipe deck. Show concise source contributions and let people inspect, correct, add or hide details. Preserve prior answers across batches. An ordinary conditional follow-up requires its prerequisite to remain valid. Defer late arrivals after a continuous deck finishes until the next opening.

**Learning priorities.** Learn evidence reliability, importance, recency, relationship strength, appropriate specificity and the value of asking separately. Compare outcomes on people whose answers did not guide the design. Track missing interests as well as incorrect or redundant questions. A lack of swipes for an undiscovered subject cannot measure its recall.

## Version boundary

This version settles how Written represents terms and the interpretation rules already agreed. It preserves the following decisions where earlier drafts differed.

| Earlier representation | Written Ontology v1.0 |
|---|---|
| Eight database roots, including Franchise | Ten design types. Franchise belongs to Work. Object, Place and Character have their own identities. |
| One primary classification path | Several verified categorical parents can contribute independently, with shared evidence counted once. |
| Trips described as events | Private episodes linked to Places. The Event type is reserved for recurring public identities. |
| Every unfamiliar compound discarded | Legitimate specific interests can remain provisional. Prefer a broader question until the evidence distinguishes the child. |
| Detailed athlete attributes as a required hierarchy | Sport is the automatic ceiling. More detail stays in evidence. |

The next design step is to define the relationship vocabulary. For each relationship, specify what it connects, its direction, how time affects its meaning, what evidence supports it and which inferences it permits. This document leaves numerical model weights, source permissions, the database and user answers unchanged.
