# Written Ontology · v1.1

**The single reference for designing Written’s ontology.** This handbook includes the term system, relationships, inference rules and growth plan. It supersedes v1.0 for design. It describes intended behavior. Deployment and database compatibility are separate engineering questions.

[Core rules](#core-rules) · [Relationships](#relationships) · [Evidence](#evidence) · [Questions and feedback](#questions-and-feedback) · [Growth](#growth) · [Term catalogue](#term-catalogue)

## Core rules

**Goal.** Discover what someone cares about and has experienced, including distinctive one-offs. Show exactly why. Ask the fewest useful questions.

1. **Keep terms simple and evidence detailed.** Add a distinction only if it changes what a person could meaningfully confirm, correct, search for or discuss. Reuse an action, role or attribute before adding a relationship or subtype.
2. **Control structure, keep discovery open.** One shared identity per meaning, with stable ID, aliases, original wording, type and relevant domains. Preserve unfamiliar candidates. A domain organizes subject matter. A subtype narrows a type.

   Display foreign proper nouns as **English name (original name)** across cards and claim labels. Use the established English title or public spelling, otherwise a reliable romanization. Preserve the original script and diacritics. Resolve names once per typed identity before pooling, using the published dictionary and current evidence. Show a confirmed identical spelling once. A printed credit or an empty original alone leaves the name unknown. Keep unresolved and conflicting names in evidence until identified. Link verified translations to one typed entity, keeping different actions separate. Preserve source text, user edits and signed answer history. A translation adds no independent support.
3. **Separate recognition, attribution and questioning.** A valid subject may have weak personal evidence. Every eligible claim needs its own answer during cold start. Confidence, personal importance and value of asking are different judgments.
4. **Learn from independent choices.** Count an outing once. Allow one diagnostic clue to nominate a tentative experience. Prefer complementary actions over repetition. Missing coverage means unknown.
5. **Preserve what the user actually said.** Keep self-report, observed behavior, inference, supporting detail and explicit feedback distinguishable. Every inference must lead back to its permitted evidence.
6. **Grow on evidence.** Two independently supported confirmations can admit a new Concept during the pilot. Predicting one interest from another requires separate validation on new people. Introduce exploration gradually.

**Example.** A pottery booking and five photos from one class describe a single episode. A later search for studio memberships is another choice. Pottery is one Activity. “Have you ever tried pottery?” resolves Experience. A Yes leaves Interest open. “Do you enjoy pottery?” is useful only if it adds information.

## Relationships

Keep three families separate. **User → Term** describes a person. **Term → Term** records a verifiable fact. **Learned associations** estimate what other interests might be worth investigating.

### User → Term

**Step 1 · Pilot profile claims.** For each person, use two claim types: `Interest(term)` and `Experience(term, active | passive)`. The term is the shared canonical term. Active means the person did the activity. Passive means they experienced it as an observer or audience member. For the same marathon, running supports active experience and watching supports passive experience. Either leaves enjoyment open.

Keep the exact action with its evidence so the system can learn how strongly it supports each claim. Pool evidence for the same person and claim before the decision, counting an order or outing once. A single observation may support multiple claims with different strengths. The wider ontology also records the relationships below for other uses.

| Relationship | Scope | Rule |
|---|---|---|
| Interest | All ten types | Includes affinity, curiosity and admiration. Favorite is an attribute requiring explicit statement or confirmation. |
| Dislike | All ten types | Requires evidence of aversion. Rejecting Interest alone is insufficient. |
| Familiarity | All ten types, internal only | Demonstrated knowledge or sustained engagement can be useful common ground. |
| Intention | All ten types, internal only | Require an explicit intention or concrete preparation. Preserve the difference between plans, speculation and action. |
| Experience | Work, Activity, Place, Event only | One relationship with an independently supported action. Experience and Interest can each exist alone. |

**Pet ownership is the sole exception.** Keep it as a private factual relationship under [Pets](#pets). Other possessions, organizational membership and following stay in evidence or private facts. Person, Group, Organization, Concept and Character use the four universal relationships only.

Use current, former or unknown status where relevant. Keep dates and history in evidence. Preserve what the user actually answered. For example, confirming a book was read establishes experience with the Work and leaves viewing its adaptation open.

| Experience target | Actions retained in evidence | Detail in evidence |
|---|---|---|
| Work | Read, watched, played, listened to | Meaningful partial engagement counts. Preserve progress, completion and version. Incidental clips or trailers alone are insufficient. |
| Activity | Tried or did the activity | One attempt counts. Preserve frequency, duration, proficiency and context. Watching someone do it cannot establish participation. |
| Place | Visited, lived in | Support each separately. Residence needs explicit support. |
| Event | Attended, participated | Support each separately. Preserve dates and editions. |

Using a device, trying a product or eating a dish can support an Activity or preference. Objects have no Experience relationship.

### Term → Term

Store each factual link once. Derive the inverse for lookup. Learn inference weights independently in each direction and by relevant role or context. A reverse lookup supplies no extra evidence.

| Link | Use |
|---|---|
| Is a type of | Categorical child → parent, such as skiing → snow sports |
| Is part of | Component → whole, including song → album or Work → franchise |
| Is a member of | Member → collective, with relevant membership period |
| Credited to | Work or Object → contributor. Roles include composer, author, director, designer, manufacturer, producer, publisher, distributor and host. Includes creation. |
| Performed by | Work or Character → performer. Retain the specific performance, portrayal and Work. |
| Appears in | Character → Work or music → Work. Distinguish original soundtrack from pre-existing music. |
| Classified as | Term → genre or style. Keep Genre and Style distinct. |
| About | Work → subject, such as a documentary → a discipline or person |
| Geographic/Cultural link | Term → geography or culture. Distinguish origin from cultural association. |
| Located in | Site, destination or event → physical location |
| Uses | Activity → Object, such as archery → bow |
| Specializes in | Role or entity → supported specialization, such as athlete → sport |

**Parents.** Ask whether the child really is a kind of the parent. Keep thematic, component and membership links separate. Allow several categorical parents. Check each independently in context. Evaluate uncertain links privately before they affect profiles or cards.

**Inference.** A child can support each ancestor, counting each original decision once per destination across all paths. A parent alone supplies no evidence for a child or sibling. Rejecting a child removes its contribution. Rejections of several distinct children can gradually weigh against a parent. Learn each link separately.

**Starting priorities.** For organizational attribution, design carries more weight than manufacturing, followed by production or publishing, then distribution or hosting. Subgroup → group begins moderate and the reverse weak. Feedback can change these priorities. Credits and membership alone cannot establish preference.

## Evidence

Keep stable evidence ID, source, observed action, date or range, permitted context, provenance and underlying episode or decision ID. Respect source permissions. Exclude hidden photos and ineligible connections. Keep private records person-specific and synthetic data separate. Only cite evidence the model received. Reject unsupported claims.

**Internal pilot.** Import and upload as people connect their apps. Start deductions only after the person submits Personality and every connected source has finished importing. Use one authorized snapshot for that person. A changed import invalidates an unfinished review. Never substitute an earlier deck for a pending one.

**Two stages per completed import**

1. **Record observations.** Copy structured actions and credits directly. Use a lightweight reader for visible image content and exact excerpts from unstructured AI reports. Keep the original attribution, separate actions, dates, episode IDs, permitted locations and OCR. An uncertain image can still contain usable text. Extract identical pixels once and keep each occurrence’s own metadata. Never promote a screenshot, an AI interpretation or a booking to a fact about the person at this stage.
2. **Investigate the person once.** Sol receives the combined, permitted observations. Look for standout musicians and clusters, media watched, places visited, activities tried, sports played and intellectual pursuits. Consider other explanations, contradictory observations and distinctive single events. Return each supported subject, relationship, reason and citations in the same response. No earlier claims or proposed answers enter the investigation.

Written validates citations, matches equivalent subjects, pools independent events and ranks questions locally. Count each outing or order once. Keep participation and enjoyment separate. Preserve earlier answers and prerequisites. Publish the report, cards and evidence together. A valid empty investigation can finish. An incomplete investigation cannot publish.

Feedback updates the answered claim and its dependent questions. A swipe never starts discovery. Learn weights and cutoffs separately from later outcomes. A missing interest is an acceptable cost of bounded discovery. It supplies no negative label.

Use these dimensions to interpret evidence. Leave unavailable ratings unknown. A reader need only report its citations, their roles and its reasoning for the proposed relationship.

| Dimension | Check |
|---|---|
| Evidence specificity | How distinctive is this action for this particular claim? Would someone without the proposed interest or experience do the same thing? |
| Independence | How many choices survive grouping the same outing, project, acquisition or motive? |
| Commitment | What voluntary effort, cost or time went toward the subject? |
| Persistence | Does it recur across known dates? |
| Diversity | Do different actions or contexts converge? |
| Rival explanation | Could work, necessity, a gift, convenience, a feed or another interest explain it? |

Commitment affects the weight of a signal. Low or unknown effort alone cannot disqualify it. The graph uses the same evidence judgment when ranking, including the original scope and assessment of competing explanations. Support and importance are relative indices. Neither is a probability. Learn cutoffs instead of setting a universal evidence count.

**Pool first, evaluate once.** For one person, join approved aliases of the same term, relationship and action across all reviewed sources available now. Keep original citations and counterevidence. Count a shared order or outing once. A weak clue can gain support from another choice. Keep unrelated tasks, different actions, and the evidence for enjoyment separate. Use one evidence judgment per pooled claim for both eligibility and ranking. New evidence can change the question. Repeating the same input cannot strengthen it.

**Check the exact claim.** Compare how likely the observed action would be with and without that particular relationship to the subject. Judge agency and motive first. A distinctive personal choice can justify asking on its own. Keep credible alternatives alongside it. Incidental context and contrary records remain visible without adding positive weight. A cancellation challenges the corresponding occurrence. It need not negate an independent preference.

**Relevance comes first.** Would this still tell us something about the person's curiosity, taste or experiences once the practical task is over? Set aside routine upkeep, chores and incidental purchases when the task explains the choice. The same subject may qualify for someone who independently pursues it. Never exclude a subject by name.

A single attributable result can strongly support an experience question. Different traces of one outing can make the occurrence clearer while counting once. Access, preparation and plans leave completion open. Judge taste separately. An action that is easy to take without liking the subject is weak evidence of preference. Aggregate rankings and underlying plays cannot count as additional independent decisions. A distinctive voluntary choice can still be enough.

| Outcome | Use |
|---|---|
| Ask | Queue every meaningful unanswered proposition with at least one supporting citation. Weak, strong and self-reported claims each need an answer. Respect explicit prerequisites. |
| Internal | Preserve context, subordinate details, unresolved compound labels and private observations without a standalone question. |
| Exclude | The proposed relationship is incidental, instrumental or unsupported. Remove it from the profile and cards. Preserve permitted source records for audit and other interpretations. |

**Cold start (written-cards-12).** Diagnostic, targeted and indirect citations all count as support. Context, conflicting evidence by itself, an unverified AI interpretation and links without a direct observation do not. Confidence, specificity, action count, source count and expected value can affect order only. Neither the reader, a graph link, a similar question nor the size of the deck can confirm a claim. Queued and deferred claims remain tentative. Preserve previous direct answers, corrections and additions. Record observed actions separately. A private observation without a valid question stays internal.

**Participation and interest.** A general interest and participation can share evidence. Start with zero extra weight from either answer when judging the other. A spectator can be interested without ever taking part. A participant can be indifferent. Keep general interest available after either answer. Only enjoyment of doing the activity requires a participation Yes.

**Future calibration.** Learn how often comparable claims are true from independent participants’ True and False answers. Measure the value of asking separately. A reviewer judgment is never a swipe. Keep automatic inference disabled until a calibrated policy has been validated on held-out people and explicitly released. Historical Infer outcomes remain available for evaluation only.

To test whether participation adds information about interest, compare predictions from the evidence alone with predictions that also use the participation answer. Include interested nonparticipants and uninterested participants. Evaluate on new people and account for question order and selection. A conditional enjoyment question alone cannot measure that relationship.

| Source | Preserve the distinction |
|---|---|
| Music | Songs and albums supply evidence for the defining composer, performer or group, an associated work and a genre. Keep plays, likes, library additions, playlist presence and deliberate additions distinct. A soundtrack does not establish viewing or playing. |
| Video and social | Read multilingual titles and channel context. Separate creators, companies and reposters. Search, subscribe, save and passive viewing differ. A production feature can be incidental. |
| Photos and screenshots | Use visible details, permitted metadata, location and screenshot text. Separate capturing something from doing it. |
| Purchases, tickets and calendars | A booking or specialist purchase can justify asking. Check gifts, household needs, transit and whether the action happened. Leave opaque shorthand unresolved. |
| Activity and learning | Separate logged participation and practice from access. |
| Conversation reports | Separate explicit statements, observable interactions, plans and model interpretations. Preserve concrete details. Work volume can reflect obligation. |

**Music and associated works.** Keep the supplied credits, title, album and distinct actions together. A playlist entry can leave who added it unknown. In the global investigation, use an explicit music credit to connect a recording to a series, film, anime, musical or game. A shared name alone is insufficient. Keep uncertain links unknown. A soundtrack can suggest interest in a work while viewing or playing needs separate evidence.

**Validation unit.** A finding must cite only observations present in the combined request. Drop a malformed finding independently. Record unresolved observations separately from negative evidence. An incomplete observation packet, unreadable response or unverifiable input blocks publication.

## Questions and feedback

Ask one concrete question at a time. Favor recognizable preferences and experiences. Avoid self-analysis, incidental content, work procedures, routine necessities and vague universal interests. Preserve previous answers across imports, paraphrases and model versions.

| Subject | Ask first | Follow-up or retained detail |
|---|---|---|
| Activity | Score participation and interest independently. | When asking about enjoyment of doing the activity, ask about participation first. A Yes opens a separately supported follow-up. Each answer labels only its own claim. |
| Music | Artists, groups and affiliated works | Keep music genres in the private summary and full review. They never take a swipe slot or gate artists. Only overlapping releases in the same known role count as redundant after a confirmation. A member’s solo work needs separate evidence. |
| Cuisine | Meaningful cuisine | Keep dishes internally. Cooking the cuisine is a separate action. |
| Concept | Informative broader subject | Ask about a specialty only with distinguishing support. Reserve independent parent and child comparisons for offline evaluation. |
| Work | Recognizable title or franchise and specific action | Keep episodes, editions, songs and albums as evidence under the appropriate claim. |
| Game | Ask about playing even with documented progress. | Only a Yes unlocks an independently justified “Do you like [title]?” for the same game. Keep both answers separate. |
| Place | Ask whether they visited, usually at city level. | Resolve the trip with few questions. Ask about a destination separately only when distinctive. Keep landmarks as evidence when they add no separate experience. |
| Event | Specific recurring public event | Preserve editions and distinguish attending from participating. |
| Direct questions | Current pet ownership, enjoying large parties and hosting when unknown | Allow sparse coverage. Never manufacture supporting evidence. |

**Music taste.** A genre tag describes a recording. Summarize listening across artists with citations, without a genre quota or an assumed preference. Keep these summaries editable and unconfirmed. A Yes confirms only the subject asked about. A soundtrack can support asking about interest in a named work. It cannot establish viewing or gameplay. Use the full reviewed music deck in experiments. Artist ranking orders artist slots only and cannot determine which works qualify.

**Related details.** A Yes answers only the exact question. Stops on a trip, dishes in a cuisine, members of a group and topics in a discipline keep their own evidence and remain unconfirmed. A separate eligible claim needs a separate answer. A parent can unlock a question without answering it.

**Choosing the level (scope-1).** During the same reading, name the nearest independently supported conversational parent for a catalogue refinement. Keep rare standalone terms intact. Pool by proposition before comparing levels. Ask about the parent by default and keep the detail and its own citations. An action specifically directed at the distinction can justify a separate question. When deliberate action is ambiguous, compare estimated interest times question validity for that person's broader and narrower questions of the same category. Prefer the broader level on ties or when narrower feedback has no advantage over an uninformative prior. A subject prerequisite, such as playing a game before asking about enjoyment, is a separate relationship.

For this comparison use the existing four-observation shrinkage toward even odds. True and False both support question validity. Only those two answers inform interest. A neutral marks an unsuitable question and leaves interest unknown. Use the latest unambiguous, visible, versioned answers for this account. These estimates guide question scope only. They never supply evidence, confirm a claim or train a shared model.

**Feedback.** Keep the exact question, claim, evidence IDs, independent episodes, model, ontology and selection versions with each response. Preserve the correction history. Check that ordinary follow-up prerequisites still hold.

| Response | Meaning |
|---|---|
| True or False | Affirm or reject that exact proposition only. A False can still be a useful question. |
| I don’t care | Retire it for this person. Learn relevance. Truth stays open. |
| Unanswered | No label. Keep available for review. |
| Correction or withdrawal | Replace or remove the earlier vote. Revisit dependent claims. |
| Addition | A user-supplied fact and possible recall gap. Keep its origin separate from blind discovery. |
| Hide or restore | Visibility changes only. Exclude hidden content from learning while hidden. |

**Opening the first deck.** Count distinct playable cards after the complete review. Apply prerequisites, previous answers and pending responses before counting. A new import opens at 30 or more. A shorter deck proceeds to bloom and full claim review without filler or automatic answers. Previously opened imports can resume with fewer than 30. Save each swipe immediately. The phone can reorder the remaining cards and unlock included follow-ups. A swipe never triggers another publication.

## Growth

### Shared vocabulary

1. Discover independently first, then allow vocabulary-assisted matching. Record which route found each Concept. Multilingual similarity proposes equivalents. A contextual check verifies identity.
2. Keep new Concepts provisional and available to their first user. During the pilot, promote after **two distinct users** each have supporting evidence and explicitly confirm the interest. Both discovery routes count equally. A related answer never counts.
3. Use rejections to recalibrate evidence weights. Record the admission threshold at promotion. Reverse promotion when corrections or withdrawals reduce qualifying support below that original threshold. Later threshold increases apply prospectively. Preserve private claims.
4. Make merges and splits reversible. Independently verify identity changes. Keep original IDs, evidence, aliases and mappings. Transfer historical answers only when meaning is clear. Recount qualifying users.

### Learned associations

| Stage | What Written can do |
|---|---|
| Start | Learn one term → another. Use supported associations to strengthen existing personal evidence only. Preserve uncertainty when data are insufficient. |
| Validate | Compare predictions with the target interest’s baseline prevalence on people whose answers did not guide the model. Require adequate independent support and repeatable improvement. |
| Explore gradually | Once validated, reserve a small, adjustable share of cards for emerging associations and randomized comparisons. A discovery question may lack a direct clue. Require confirmation before turning that prediction into a claim. |
| Add complexity | Use combinations only when they predict better than simpler links on new people. Learn the exploration share, question cutoffs and evidence weights from feedback. |

For example, a rise from 5% to 25% can be more informative than 80% to 85%. Check sample size and uncertainty. The two-user vocabulary threshold says nothing about predictive reliability. Automatic claims based solely on correlations remain undecided.

**Keep learning honest.** Initially check useful claims across confidence levels, including obvious ones. Retain occasional checks as Written learns which questions to omit. For offline parent and child comparisons, vary order and allow independent answers even after a No. Two Yes answers leave preferred specificity unresolved. Measure missing interests, mistaken claims and redundant questions separately. Swipes alone cannot reveal interests Written never proposed.

**Compare one change at a time.** Use the same subject decision for live and archived evidence. Freeze eligible terms, citations and question budgets before scoring against answers. Report missing reviews separately from rejections and rank misses. Count how many decisions actually exercise the difference between methods. With zero such decisions, the comparison is inconclusive.

## Term catalogue

**Ten types.** Person, Group, Organization, Work, Activity, Concept, Object, Place, Event and Character. The tables below preserve the vocabulary boundaries. Named examples illustrate distinctions and should never become hints for a particular person.

### Domains

A term may belong to several of the 28 domains. Evaluate interest by context and account for correlated evidence across domains.

| 1–7 | 8–14 | 15–21 | 22–28 |
|---|---|---|---|
| Music | Sports | Design & architecture | Business & finance |
| Film & television | Fitness & wellness | Crafts & collecting | Languages & cultures |
| Digital media | Food & drink | Science & mathematics | Vehicles & transportation |
| Literature | Travel & geography | Technology & engineering | Home & gardening |
| Games | Nature & outdoors | History & archaeology | Education & career |
| Visual arts | Animals & pets | Philosophy & religion | Social life & community |
| Performing arts | Fashion & beauty | Society & politics | Lifestyle & routines |

### Person

Public-facing real individuals, including niche and pseudonymous figures. Exclude private acquaintances. A person can have several independently evidenced roles. Derive overall interest from role-specific support. Each role allows one specialization dimension and multiple supported values. Stop at the listed ceiling. Leave unknowns open.

| Specialization ceiling | Roles |
|---|---|
| Genre | Singer, Rapper, Composer, Songwriter, Lyricist, Music producer, Conductor, DJ, Director, Screenwriter, Film/TV producer, Showrunner, Playwright, Manga/Comic creator |
| Instrument | Instrumentalist |
| Medium | Actor, Voice actor, Animator, Visual artist |
| Program category | Host/Presenter |
| Dance genre | Choreographer, Dancer |
| Subject | Content creator, Streamer, Commentator, Critic/Reviewer, Educator, Influencer, Podcaster, Journalist |
| Literary genre | Author |
| Tradition | Poet, Religious/Spiritual figure |
| Illustration category | Illustrator |
| Language | Translator |
| Mobile or console | Game designer, Game director, Game developer |
| Sport or activity | Athlete, Coach, Fitness instructor, Referee/Official |
| Format | Comedian |
| Art category | Art curator |
| Culinary specialty | Chef/Baker |
| Beverage | Bartender/Sommelier |
| Industry | Entrepreneur, Executive, Investor/Analyst/Consultant |
| Academic discipline | Researcher/Scholar |
| School | Philosopher |
| Technology field | Inventor |
| Engineering discipline | Engineer |
| Medical specialty | Medical professional |
| Jurisdiction | Politician/Diplomat |
| Kingdom or dynasty | Monarch/Royal figure |
| Historical conflict | Military leader |
| Cause | Activist, Philanthropist |
| Legal field | Legal professional |
| Design discipline | Designer |
| Styling area | Stylist |
| Exploration activity | Explorer/Adventurer |
| Craft | Artisan/Craftsperson |
| Era, fallback only | Historical figure |
| No deeper specialization | Cinematographer, TV personality, Film editor, Literary editor, Game producer, Magician, Performance artist, Model, Socialite |

The 74 roles include competitive players under Athlete, science communicators under Educator, essayists under Author, photographers and sculptors under Visual artist, architects under Designer and sports executives under Executive. Streamer subjects may be specific games. Keep positions in evidence and PC-only cases unforced. Map revolutionaries by actual activity. Omit separate stunt performer, wellness practitioner, restaurateur and beverage producer roles.

### Group

Require a recognizable collective identity. Keep Musical group, Performing ensemble, Comedy troupe, Creative partnership, Competitive team, Movement/School and Public family/Dynasty. Exclude fandoms and informal audiences. Only identifiable movements qualify. Preserve explicit self-association separately. Prefer the membership for the relevant Work or Event, then the historical period. Link independent organizational identities. Fictional collectives are Characters.

### Organization

Classify by function. Company, Brand and Platform specialize by industry, Academic institution by academic field, Public institution by institutional field, Nonprofit organization by cause or field. Political party stands alone. Allow multiple functions. Companies include retailers. Public institutions include governmental and intergovernmental bodies. Merge identical brand and company identities. Link distinct brands to parents. Branches are Places. Using a platform alone establishes no preference.

### Work

Musical composition and Narrative work specialize by genre. Nonfiction work and Entertainment program specialize by subject. Interactive work uses mobile or console. Album starts at low importance. Medium is an attribute.

Merge adaptations, sequels, installments, episodes, seasons and editions. Keep one composition across recordings, performances and ordinary excerpts. Independently recognizable compositions stand alone. Separate spin-offs and link via the shared universe. A franchise is a Work. Individual posts, articles, papers and videos, including independent YouTube documentaries, serve as evidence for creators or subjects.

### Activity

Use the shallowest grouping with real shared motivation or conversational overlap. A parent may only organize terms. Keep trying, watching, practicing, teaching and enjoying distinguishable through actions and evidence. Reuse an Object for different pursuits such as playing and collecting instruments. Score general collecting and specific interests independently.

| Area | Keep these boundaries |
|---|---|
| Sports | Shared parents are Snow sports, Cue sports and Martial arts. Skiing and snowboarding stay distinct. Mainstream sports stand alone. Keep ordinary variants with their sport. Paddling and diving disciplines stand independently. |
| Fitness | Strength training, Track and field, Gymnastics. Keep running, cycling, CrossFit and HYROX independent. |
| Outdoors | Climbing, Equestrian sports, Motorsports, Wildlife watching. Keep hiking, camping, fishing, foraging, sailing and off-roading distinct. No general outdoors or aerial sports parent. |
| Performance | Playing musical instruments with direct instrument children, Singing, Dancing, Acting, Music creation, Music production, Comedy performance. Keep karaoke, rapping, beatboxing, DJing, conducting, choreography, musical theatre and magic independent. |
| Visual arts and crafts | Drawing, Painting, Photography, Woodworking, Jewelry making. Watercolor can be a child. Keep depicted subjects in evidence. Fiber arts activities stand alone. No paper crafts or design umbrella. |
| Games | Video gaming, Board gaming, Model building, Collecting. Poker, trading card games, chess, Go, mahjong and specific puzzles can stand alone. Named games are Works. |
| Food and home | Consolidate all cooking variants under Cooking and baking under Baking. Keep cuisine and techniques as context. Keep coffee preparation, gardening, home improvement, wine tasting, bar hopping, café hopping and pet training. Omit dining out and other beverage tastings. |
| Learning | Reading, Writing, Language learning, Programming. Each language is a distinct child of Language learning. Journaling, debate, genealogy and building robots can stand alone. |
| Travel | Prefer destinations and distinctive styles over generic travel. Retain backpacking, solo travel, road trips, cruises, luxury travel, beach vacations, recreational train travel, resort travel and national parks. Combine museum and gallery visiting. |
| Entertainment | Keep genre-specific concerts, raving, music festivals, plays, musicals, opera, dance performances, live comedy, sport-specific live attendance and film festivals. Omit routine cinema and IMAX. Ask about specific recurring conventions and cultural festivals. Theme and water parks can be activities. For zoos, aquariums and botanical gardens start with the visit. |
| Community | Hosting includes organizing gatherings and group outings. Distinguish clubbing and large parties. Keep Volunteering/Fundraising, Charitable giving and Activism by cause. Keep meditation, tarot reading and astrology. Use Religion under Concept for broad religious categories. |

### Concept

Use zero or more of nine ordinary subtypes. **Genre, Style, Discipline, Culture, Subculture, Language, Cuisine, Religion, Cause.** Allow a direct domain assignment. Prefer at most three English words. Keep established longer names if supported and shortening changes meaning.

- Start with the simplest informative subject supported by the observations. For each added qualifier, ask what the person chose that the broader subject alone cannot explain. Bind that distinction to its own citations. A single diagnostic choice can justify several distinctions. Repeated incidental exposure cannot. Keep unsupported details in evidence. A broader subject needs its own assessment and never inherits a narrower answer. Preserve established units and named identities intact.
- Evaluate a combination separately from evidence of this person's taste. Preserve a named identity or established unit intact, regardless of word count. Ask whether people recognize the combination, could seek it independently, whether it explains their choices better than its components and whether existing roles, attributes or links already express it.
- **Keep** a distinct intersection when a diagnostic choice or independent choices distinguish it from alternatives. Vary one component at a time. **Simplify** to one independently supported subject when a qualifier is incidental. **Decompose** a bundle or an existing relationship into linked terms. Each potential endpoint requires its own evidence. One natural question can express a typed relationship. Keep unsupported distinctions internal without manufacturing a parent vote. Prefer conversational wording and preserve the original evidence and signed answer.
- As evidence accumulates, compare how well the intersection and its components predict later voluntary choices on held-out people. Keep concept recognition, personal support and the decision to ask separate. Missing alternatives and unasked questions supply no negative label.
- National cultures and cuisines can have regional children. Ethnic cultures can have multiple appropriate parents. Link languages and religions to relevant cultures. Avoid assuming identity or affiliation from interest.
- Era starts as an attribute. Explicit interest or strong cross-domain evidence can justify a Concept. Theme remains internal until substantial support across distinct Works. Omit separate Topic, Tradition, Lifestyle, Ideology, Movement/School of thought, generational and meme subtypes.

### Object

Prefer general objects and one primary functional subtype. Keep models and individual purchases as evidence. Use Asset, Animal, Plant, Food, Beverage, Musical instrument, Physical tool/equipment, Digital tool, Clothing, Footwear, Accessories, Electronic device and Vehicle. Clothing & Accessories is the umbrella for its three children.

Assets include recognizable financial and digital assets. Keep specific financial products, individual NFTs and ordinary virtual possessions in evidence. Food includes ingredients and dishes. Collecting is an Activity. Figurine survives as a term with subtype open. Omit separate toy, household, personal care, health product, material, collectible and catch-all subtypes.

### Pets

Substantial ongoing responsibility qualifies as ownership. Cohabitation alone is insufficient. Keep a private record per distinguishable pet or species-level evidence when uncertain. Preserve species, searchable breed including mixed or unknown, dates and current, former, deceased or unknown status. Never infer death or continued ownership from an old photo.

Record acquisition where known, prioritizing purchase, adoption through an organization and personal rescue. Also allow rehoming, gifts, inheritance, birth into the household or unknown. Prioritize living arrangement (together, part-time, elsewhere, unknown) and distinguish caregiving (primary, shared, occasional, unknown). Keep liking a species and explicit willingness to live with one independent of ownership.

### Place

Country, Region, City, Natural destination, Attraction, Establishment. One identity per destination. Link trips as private episodes. Coordinates, addresses, stops and purpose stay in context. Distinguish transit using duration, location, activity and itinerary. A nearby landmark alone cannot establish a visit. Require deliberate preference or a distinctive experience for a local establishment.

### Event

Only independently recognizable recurring public Festivals, Conventions and Competitions. Consolidate annual and geographical editions unless both identity and audience are distinct. Link organizers and venues separately. Award ceremonies, industry exhibitions, ordinary concerts, private trips and one-off occasions stay in evidence.

### Character

Public fictional individuals and collectives only. No subtypes or ambiguity cards. Merge aliases, portrayals and adaptations wherever defensible. Exclude personal characters. Link relevant Works and domains. Character interest can corroborate an independently proposed Work or franchise interest. It cannot confirm it. Preserve its source. A mere appearance cannot establish interest, consumption or an explicit vote.

---

**Maintaining the handbook.** Update the affected rule in place when a decision changes. Keep one current edition at this path and use version history for earlier decisions. Keep personal data, experiment results, implementation status and discussion transcripts outside the handbook.
