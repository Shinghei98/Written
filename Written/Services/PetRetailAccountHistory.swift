import Foundation

enum PetRetailAccountHistory {
    @MainActor
    static func configuration(for source: OrderHistorySource) -> WebHistoryImporter.Config {
        let isPetSmart = source == .petsmart
        let domain = isPetSmart ? "petsmart.com" : "chewy.com"
        let start = URL(string: isPetSmart ? "https://www.petsmart.com/account/about-you/"
                                         : "https://www.chewy.com/app/account/orderhistory")!
        let ready: Set<String> = isPetSmart ? ["/account", "/account/about-you"]
            : ["/app/account/orderhistory", "/app/account/order-history", "/app/account/orders"]
        let landing: Set<String> = isPetSmart ? ["/", "/account/order-history"]
            : ["/", "/app/account", "/app/account/dashboard", "/app/account/overview"]
        func allows(_ url: URL) -> Bool {
            guard url.scheme == "https", url.user == nil, url.password == nil,
                  url.port == nil || url.port == 443, let host = url.host?.lowercased() else { return false }
            return host == domain || host.hasSuffix(".\(domain)")
        }
        func path(_ url: URL) -> String {
            "/" + url.path.trimmingCharacters(in: CharacterSet(charactersIn: "/")).lowercased()
        }
        func isStorefront(_ url: URL) -> Bool { allows(url) && url.host == start.host }

        var config = WebHistoryImporter.Config(
            title: source.name, startURL: start,
            isLoginPage: { url in
                allows(url) && (url.path.contains("/login") || url.path.contains("/sign-in")
                    || url.path.hasPrefix("/auth/") || url.host?.hasPrefix("login.") == true)
            },
            isReady: { isStorefront($0) && ready.contains(path($0)) },
            redirect: { isStorefront($0) && landing.contains(path($0)) ? start : nil },
            script: script,
            allowsMainFrameURL: allows
        )
        config.scriptArguments = ["isPetSmart": isPetSmart]
        return config
    }

    static let script = #"""
    const petSmart = typeof isPetSmart !== 'undefined' && isPetSmart;
    const store = petSmart ? 'PetSmart' : 'Chewy';
    const accountPath = petSmart ? /^\/account(?:\/|$)/i : /^\/app\/account(?:\/|$)/i;
    const historyPath = petSmart ? /^\/account\/(?:order-history|orders)\/?$/i
        : /^\/app\/account\/(?:order-?history|orders)\/?$/i;
    const petPath = petSmart ? /^\/account\/(?:about-you|my-?pets|pets|pet-?profiles?)(?:\/|$)/i
        : /^\/app\/(?:account\/(?:my-?pets|pets|pet-?profiles?)|pet\/profiles?)(?:\/|$)/i;
    const petListPaths = petSmart ? ['/account/about-you/']
        : ['/app/account/pets','/app/account/pet-profiles','/app/account/petprofile','/app/account/petprofiles'];
    const productPath = petSmart ? /-(\d+)\.html\/?$/i : /\/dp\/(\d+)(?:\/|$)/i;
    const itemNodes = '[data-testid*="order-item" i], [data-qa*="order-item" i], [class*="order-item" i], [data-line-item-id]';
    const bridge = window.webkit.messageHandlers.writtenOrderProgress;
    const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
    const entries = new Map();
    const visitedOrders = new Set();
    let pages = 0;
    let incompleteOrders = false;
    const text = value => (value || '').replace(/\s+/g, ' ').trim();
    const sameOriginURL = (href, base) => {
        if (!href) return null;
        try {
            const url = new URL(href, base || document.URL);
            return url.origin === location.origin && !url.username && !url.password ? url : null;
        } catch { return null; }
    };
    const accountURL = (href, base) => {
        const url = sameOriginURL(href, base);
        return url && accountPath.test(url.pathname) ? url : null;
    };
    const historyURL = (href, base) => {
        const url = accountURL(href, base);
        return url && historyPath.test(url.pathname) ? url : null;
    };
    const petURL = (href, base) => {
        const url = sameOriginURL(href, base);
        return url && petPath.test(url.pathname) ? url : null;
    };
    const challenge = doc => [...doc.querySelectorAll('input[type="password"], input[name*="captcha" i], form[action*="captcha" i]')]
        .some(element => !petSmart || usable(element))
        || /^(?:access denied|robot check|verify you are human)$/i.test(text(doc.title));
    const main = doc => doc.querySelector('main, [role="main"]') || doc.body;
    const emptyOrders = doc => /\b(?:no orders found|no order history|you (?:haven’t|haven't|have not) placed (?:any )?orders|no recent orders|you have no orders)\b/i
        .test(text(main(doc)?.innerText));
    const emptyPets = doc => /\b(?:add your first pet|no pet profiles|no pets yet|no pets have been added|you (?:don’t|don't|do not) have (?:any )?pets|you (?:haven’t|haven't|have not) added (?:any )?pets)\b/i
        .test(text((petSection(doc) || main(doc))?.innerText));
    const usable = element => !element.disabled && !element.closest('[hidden], [inert], [aria-hidden="true"], [aria-disabled="true"]')
        && element.getClientRects().length;
    const orderCard = '[data-testid*="order-card" i], [data-qa*="order-card" i], [data-order-id], [data-order-number]';
    const orderPath = /\/(?:order-?details?|order-?history|orders?)(?:\/|$)/i;
    function orderLinks(doc) {
        const found = new Map();
        for (const link of doc.querySelectorAll('main a[href], [role="main"] a[href], a[href*="order" i]')) {
            if (link.closest('header, footer, nav, [role="navigation"]')) continue;
            const url = accountURL(link.getAttribute('href'), doc.URL);
            if (!url || !orderPath.test(url.pathname)) continue;
            const id = [...url.searchParams].find(([key]) => /^(order|orderid|orderno|ordernumber)$/i.test(key))?.[1]
                || (petSmart && /\/order-?details?\/?$/i.test(url.pathname) && url.searchParams.get('id'))
                || url.pathname.match(/\/(?:order-?details?|order-?history|orders?)\/(?:details\/)?([A-Za-z0-9-]*\d[A-Za-z0-9-]*)\/?$/i)?.[1];
            if (id && /^[A-Za-z0-9-]+$/.test(id) && !found.has(id)) found.set(id, {link, url, id});
        }
        if (petSmart) for (const card of doc.querySelectorAll(orderCard)) {
            const id = card.dataset.orderId || card.dataset.orderNumber
                || text(card.textContent).match(/\border\s*(?:number|#)\s*:?\s*([A-Z0-9-]*\d[A-Z0-9-]*)/i)?.[1];
            if (id && /^[A-Za-z0-9-]+$/.test(id) && !found.has(id)) found.set(id, {link:card, url:null, id});
        }
        return [...found.values()];
    }
    const itemLink = link => sameOriginURL(link.getAttribute('href'), link.ownerDocument.URL)?.pathname.match(productPath)?.[1];

    async function until(read, attempts = 40) {
        for (let i = 0; i < attempts; i++) {
            const result = read();
            if (result) return result;
            await delay(400);
        }
        return null;
    }

    async function frameFor(url, ready) {
        const frame = document.createElement('iframe');
        frame.style.cssText = 'position:fixed;left:-10000px;top:0;width:1100px;height:1200px;border:0';
        frame.src = url.href;
        document.body.appendChild(frame);
        const doc = await until(() => {
            try {
                const live = frame.contentDocument;
                if (!live || (!accountURL(live.URL) && !petURL(live.URL))) return null;
                if (challenge(live)) return live;
                return live.readyState !== 'loading' && ready(live) ? live : null;
            } catch { return null; }
        });
        return { frame, doc: doc && !challenge(doc) ? doc : null };
    }

    async function publish(batch) {
        const added = [];
        for (const entry of batch) {
            const key = entry.petProfile
                ? entry.petProfile.id ? ['pet', entry.petProfile.id]
                    : ['pet', '', entry.title.toLowerCase(), (entry.petProfile.species || '').toLowerCase()]
                : [entry.order, entry.productID || '', entry.title.toLowerCase()];
            const identity = JSON.stringify(key);
            if (!entries.has(identity)) {
                entries.set(identity, entry);
                added.push(entry);
            }
        }
        await bridge.postMessage({kind:'orders', orders:added});
    }

    const petCard = '[data-testid*="pet-card" i], [data-qa*="pet-card" i], [data-testid*="pet-profile-card" i], [class*="pet-card" i], [data-pet-id]';
    function petSection(doc) {
        if (!petSmart) return null;
        const area = doc.querySelector('[data-testid*="furry-family" i], [data-qa*="furry-family" i], [id*="furry-family" i]');
        if (area) return area;
        const heading = [...doc.querySelectorAll('h1, h2, h3, h4, [role="heading"]')]
            .find(element => /^(?:my furry family|my pets|pet profiles)$/i.test(text(element.textContent)));
        return heading?.closest('section, [role="region"], article') || heading?.parentElement?.parentElement || null;
    }

    function petEntries(doc, scope = doc) {
        const result = [];
        const stableID = value => typeof value === 'number' || /^[A-Za-z0-9_-]+$/.test(value || '') ? String(value ?? '') : '';
        const scalar = value => typeof value === 'string' || typeof value === 'number' ? text(String(value)) : undefined;
        function add(record, trusted) {
            if (!record || typeof record !== 'object') return;
            const name = scalar(record.petName ?? record.name);
            const species = scalar(record.species?.name ?? record.species ?? record.animalType ?? record.petType ?? record.type);
            const breed = scalar(record.breed?.name ?? record.breed ?? record.breedName);
            if (!name || !(trusted || record.petName) || (!species && !breed && !record.petId && !record.petProfileId
                && !record.id && !record.birthday && !record.gotchaDay)) return;
            const id = stableID(record.petId ?? record.petProfileId ?? record.id);
            const profile = {
                id: id || undefined, species, breed,
                birthday: scalar(record.birthDate ?? record.dateOfBirth ?? record.birthdate ?? record.birthday),
                age: scalar(record.age), sex: scalar(record.sex ?? record.gender),
                weight: scalar(record.weight?.value ?? record.weight ?? record.weightInPounds),
                weightUnit: scalar(record.weight?.unit ?? record.weightUnit ?? (record.weightInPounds ? 'lb' : undefined)),
                gotchaDay: scalar(record.gotchaDay ?? record.gotchaDate ?? record.adoptionDate ?? record.adoptedDate)
            };
            result.push({order:'', asin:'', title:name, date:'', petProfile:profile});
        }
        for (const element of scope.querySelectorAll('script[type="application/json"], script#__NEXT_DATA__')) {
            let json;
            try { json = JSON.parse(element.textContent); } catch { continue; }
            const pending = [{value: json, trusted: false}];
            while (pending.length) {
                const {value, trusted} = pending.pop();
                if (!value || typeof value !== 'object') continue;
                if (Array.isArray(value)) {
                    for (const child of value) pending.push({value:child, trusted});
                    continue;
                }
                add(value, trusted);
                for (const [key, child] of Object.entries(value)) {
                    pending.push({value:child, trusted: /^(pets|petprofiles|petlist|petslist|petprofile|pet)$/i.test(key)});
                }
            }
        }
        const container = scope === doc ? petSection(doc) || doc : scope;
        const cards = [...container.querySelectorAll(petCard + ', form')];
        if (scope !== doc) cards.push(scope);
        for (const card of cards) {
            const petName = card.querySelector('input[name="petName" i], input[id*="pet-name" i]');
            if (petSmart && container === doc && card.matches('form') && !petName && scope === doc) continue;
            const name = text(card.querySelector('[data-testid*="pet" i][data-testid*="name" i], [data-qa*="pet" i][data-qa*="name" i]')?.textContent)
                || text(petName?.value || card.querySelector('input[name="name" i]')?.value)
                || text(card.querySelector('h2, h3, h4')?.textContent);
            if (!name) continue;
            const fields = {};
            for (const label of card.querySelectorAll('dt, label')) {
                const key = text(label.textContent).toLowerCase().replace(/:$/, '');
                const names = {species:'species', 'pet type':'species', breed:'breed', birthday:'birthday', 'birth date':'birthday',
                    'date of birth':'birthday', age:'age', gender:'gender', sex:'sex', weight:'weight', 'weight unit':'weightUnit',
                    'gotcha day':'gotchaDay', 'gotcha date':'gotchaDay', 'adoption date':'gotchaDay'};
                if (!names[key]) continue;
                const control = label.control;
                fields[names[key]] = control?.selectedOptions?.[0]?.textContent || control?.value || label.nextElementSibling?.textContent;
            }
            const link = [...card.querySelectorAll('a[href]')].map(a=>petURL(a.getAttribute('href'),doc.URL)).find(Boolean);
            const id = link?.searchParams.get('petId') || link?.pathname.match(/\/(?:pets|pet-?profiles?)\/(?:edit\/)?([\w-]*\d[\w-]*)\/?$/i)?.[1]
                || card.getAttribute('data-pet-id');
            for (const input of card.querySelectorAll('input[name], select[name]')) {
                const field = {pettype:'species', species:'species', breed:'breed', birthdate:'birthday', birthday:'birthday',
                    dateofbirth:'birthday', gotchaday:'gotchaDay', adoptiondate:'gotchaDay', gender:'gender', sex:'sex',
                    weight:'weight', weightunit:'weightUnit'}[input.name.toLowerCase().replace(/[-_]/g, '')];
                if (field && !fields[field]) fields[field] = input.selectedOptions?.[0]?.textContent || input.value;
            }
            add({ name, id, ...fields }, true);
        }
        const unique = new Map();
        for (const entry of result) {
            const key = entry.petProfile.id || entry.title.toLowerCase() + '|' + (entry.petProfile.species || '');
            const previous = unique.get(key);
            if (previous) {
                entry.petProfile = {...previous.petProfile,
                    ...Object.fromEntries(Object.entries(entry.petProfile).filter(([,value])=>value != null && value !== ''))};
            }
            unique.set(key, entry);
        }
        // A card without an id can repeat a structured profile on the same page.
        const withID = new Set([...unique.values()].filter(x=>x.petProfile.id).map(x=>x.title.toLowerCase()));
        return [...unique.values()].filter(x=>x.petProfile.id || !withID.has(x.title.toLowerCase()));
    }

    const structuralPaginator = '[data-testid*="pagin" i], [data-qa*="pagin" i], nav[aria-label*="pagin" i], [class*="pagination" i]';
    function nextControl(doc, subject) {
        const label = subject === "pets" ? /^(?:(?:go to )?next(?: page)?|(?:load|show|see|view) more(?: pets| pet profiles)?)$/i
            : /^(?:(?:go to )?next(?: page)?|(?:load|show|see|view) more(?: orders)?|(?:view|show) older orders)$/i;
        const direct = [...doc.querySelectorAll('main a[href], main button, main [role="button"], [role="main"] a[href], [role="main"] button, [role="main"] [role="button"], a[rel~="next"]')]
            .find(control => usable(control) && (control.getAttribute('rel')?.split(/\s+/).includes('next')
                || label.test(text(control.getAttribute('aria-label') || control.textContent))));
        if (direct) return direct;
        for (const nav of doc.querySelectorAll(structuralPaginator)) {
            const current = nav.querySelector('[aria-current="page"], [aria-selected="true"], .active');
            if (!current) continue;
            const number = Number(text(current.textContent));
            if (!number) continue;
            const next = [...nav.querySelectorAll('a[href], button')].find(el => usable(el) && Number(text(el.textContent)) === number + 1);
            if (next) return next;
        }
        return null;
    }

    const petSignature = doc => petEntries(doc).map(entry=>entry.petProfile.id || entry.title).sort().join('|') + '|'
        + [...doc.querySelectorAll('main a[href]')].map(link=>petURL(link.getAttribute('href'),doc.URL)?.href || '').join('|');
    const navigationLink = (control, doc, route) => {
        if (!control.matches('a[href]')) return null;
        const href = control.getAttribute('href');
        if (!href || href.startsWith('#')) return null;
        const next = route(href, doc.URL);
        if (!next) throw new Error(`${store} linked outside the account history.`);
        return next;
    };
    const profileDetail = url => /\/(?:pets|pet-?profiles?)\/(?:edit\/)?[\w-]*\d[\w-]*\/?$|[?&]petId=/i.test(url.href);
    const petAccountLinks = doc => [...doc.querySelectorAll('a[href]')]
        .map(link => petURL(link.getAttribute('href'), doc.URL))
        .filter(url => url && (petSmart ? /^\/account\/(?:about-you|my-?pets|pets|pet-?profiles?)\/?$/i
            : /^\/app\/(?:account\/(?:my-?pets|pets|pet-?profiles?)|pet\/profiles?)\/?$/i).test(url.pathname)
            && !url.searchParams.has('action') && !profileDetail(url));
    const petActionLabel = button => text(button.getAttribute('aria-label') || button.textContent);
    const petEditButtons = doc => [...(petSection(doc)?.querySelectorAll('button, [role="button"]') || [])]
        .filter(button => usable(button) && !/\b(?:add|delete|remove|save|new|memorial|close|cancel)\b/i.test(petActionLabel(button))
            && (button.closest(petCard) || button.getAttribute('aria-haspopup') === 'dialog'
                || /\b(?:edit|view)\b.*\b(?:pet|profile)\b/i.test(petActionLabel(button))));

    async function readPetDialogs(doc, details) {
        const opened = new Set();
        const dialogs = () => [...doc.querySelectorAll('dialog[open], [role="dialog"]')].filter(usable);
        const buttons = petEditButtons(doc);
        let complete = true;
        for (let index = 0; index < buttons.length; index++) {
            const button = petEditButtons(doc)[index];
            if (!button || opened.has(button)) return false;
            opened.add(button);
            const prior = dialogs();
            const cardID = button.closest('[data-pet-id]')?.getAttribute('data-pet-id');
            button.click();
            const dialog = await until(() => dialogs().find(candidate => !prior.includes(candidate)));
            if (!dialog) return false;
            const pets = await until(() => {
                const rows = petEntries(doc, dialog);
                return rows.length ? rows : null;
            });
            if (pets) {
                if (cardID && pets.length === 1 && !pets[0].petProfile.id) pets[0].petProfile.id = cardID;
                details.push(...pets);
            }
            const close = [...dialog.querySelectorAll('button, [role="button"]')]
                .find(control => usable(control) && /^(?:close(?: dialog| modal)?|cancel|back|[×✕])$/i.test(petActionLabel(control)));
            if (!close) return false;
            close.click();
            if (!await until(() => !dialogs().includes(dialog))) return false;
            if (!pets) complete = false;
        }
        return complete;
    }

    async function scanPets() {
        const candidates = [...petAccountLinks(document), ...petListPaths.map(path => petURL(path, document.URL))];
        const tried = new Set();
        const petReady = page => (petURL(page.URL) || (petSmart && page === document && petSection(page)))
            && (petEntries(page).length || emptyPets(page) || petEditButtons(page).length
            || [...page.querySelectorAll('main a[href]')].some(a => {
                const url = petURL(a.getAttribute('href'), page.URL);
                return url && profileDetail(url);
            }));
        if (petSmart && petReady(document)) candidates.unshift(new URL(document.URL));
        for (const url of candidates) {
            if (!url || tried.has(url.href)) continue;
            tried.add(url.href);
            let {frame, doc} = url.href === document.URL && petReady(document)
                ? {frame:null, doc:document} : await frameFor(url, petReady);
            const visited = new Set();
            let found = false, complete = true;
            try {
                while (doc) {
                    const key = doc.URL + '|' + petSignature(doc);
                    if (visited.has(key)) return false;
                    visited.add(key);
                    const cards = petEntries(doc);
                    const details = [];
                    const links = new Map([...doc.querySelectorAll('main a[href], [role="main"] a[href]')].flatMap(anchor => {
                        const item = petURL(anchor.getAttribute('href'), doc.URL);
                        return item && item.href !== doc.URL && profileDetail(item)
                            && !/\b(?:add|new|delete|remove)\b/i.test(text(anchor.textContent || anchor.getAttribute('aria-label')))
                            ? [[item.href, item]] : [];
                    }));
                    for (const detail of links.values()) {
                        const item = await frameFor(detail, page => petURL(page.URL) && petEntries(page).length);
                        try {
                            const pets = item.doc ? petEntries(item.doc) : [];
                            if (!pets.length) complete = false;
                            details.push(...pets);
                        } finally { item.frame.remove(); }
                    }
                    if (petSmart && !await readPetDialogs(doc, details)) complete = false;
                    const profiles = new Map(cards.map(entry => [
                        entry.petProfile.id || entry.title.toLowerCase(), entry
                    ]));
                    for (const detail of details) {
                        const name = detail.title.toLowerCase();
                        const key = detail.petProfile.id || name;
                        const card = profiles.get(key) || profiles.get(name);
                        if (card) {
                            detail.petProfile = {...card.petProfile,
                                ...Object.fromEntries(Object.entries(detail.petProfile).filter(([,value])=>value != null && value !== ''))};
                            if (key !== name && !profiles.get(name)?.petProfile.id) profiles.delete(name);
                        }
                        profiles.set(key, detail);
                    }
                    if (profiles.size || emptyPets(doc)) {
                        found = true;
                        await publish([...profiles.values()]);
                    }
                    const next = nextControl(doc, "pets");
                    if (!next) break;
                    let href;
                    try { href = navigationLink(next, doc, petURL); }
                    catch { complete = false; break; }
                    if (href && href.href !== doc.URL) {
                        const following = await frameFor(href, petReady);
                        frame?.remove();
                        frame = following.frame;
                        doc = following.doc;
                    } else {
                        const before = petSignature(doc);
                        next.click();
                        doc = await until(() => {
                            const loaded = frame ? frame.contentDocument : document;
                            return loaded && petReady(loaded) && !challenge(loaded) && petSignature(loaded) !== before ? loaded : null;
                        });
                    }
                    if (!doc) complete = false;
                }
                if (found) return complete;
            } finally { frame?.remove(); }
        }
        return false;
    }

    function purchases(card, id, fallbackDate) {
        const dateNode = card.querySelector('time, [data-testid*="order-date" i], [data-qa*="order-date" i]');
        const date = text(dateNode?.textContent || dateNode?.getAttribute('datetime'))
            || (text(card.textContent).match(/(?:order placed|order date|ordered on)\s*:?\s*([A-Z][a-z]+\.? \d{1,2}, \d{4}|\d{1,2}\/\d{1,2}\/\d{2,4})/i) || [])[1]
            || fallbackDate || '';
        const batch = [];
        const linked = [...card.querySelectorAll('a[href]')].filter(itemLink);
        const unlinked = petSmart ? [...card.querySelectorAll(itemNodes)].filter(row =>
            !linked.some(link => row.contains(link)) && !row.querySelector(itemNodes)) : [];
        for (const item of [...linked, ...unlinked]) {
            if (item.closest('header, footer, nav, aside, [data-testid*="recommend" i]')) continue;
            const isLink = item.matches('a[href]');
            const row = isLink ? item.closest(itemNodes + ', li') : item;
            const productID = (isLink ? itemLink(item) : null) || row?.getAttribute('data-product-id') || undefined;
            const name = row?.querySelector('[data-testid*="product-name" i], [data-qa*="product-name" i], [itemprop="name"], h3, h4');
            const title = text((isLink && (item.getAttribute('title') || item.textContent))
                || name?.textContent || item.querySelector('img')?.alt);
            if (!title || /^(?:reorder|buy again|see details|view product)$/i.test(title)) continue;
            const quantity = row?.getAttribute('data-quantity') || text(row?.textContent).match(/\b(?:quantity|qty)\s*[:x]?\s*(\d+)/i)?.[1];
            batch.push({order:id, asin:'', title, date, productID, quantity});
        }
        return {batch, date};
    }

    async function scanOrderPage(doc) {
        if (challenge(doc) || !historyURL(doc.URL)) throw new Error(`${store} did not open an order-history page.`);
        const found = orderLinks(doc);
        if (!found.length && !emptyOrders(doc)) throw new Error(`${store} returned an unrecognized order list.`);
        for (const {id,url,link} of found) {
            if (visitedOrders.has(id)) continue;
            visitedOrders.add(id);
            let card = link.closest(orderCard + ', article, li');
            if (!card || (!card.querySelector(itemNodes) && ![...card.querySelectorAll('a[href]')].some(itemLink))) {
                card = link.parentElement;
                while (card?.parentElement && card.parentElement !== doc.body
                    && !found.some(other=>other.id !== id && card.parentElement.contains(other.link))) {
                    card = card.parentElement;
                }
            }
            const preview = purchases(card || link, id, '');
            if (!url) {
                await publish(preview.batch);
                if (!preview.batch.length || card?.querySelector('button[data-testid*="order-detail" i]')) incompleteOrders = true;
                continue;
            }
            const detail = await frameFor(url, page => accountURL(page.URL) &&
                (!historyURL(page.URL) || new URL(page.URL).searchParams.toString() === url.searchParams.toString())
                && (page.querySelector(itemNodes) || [...page.querySelectorAll('main a[href], [role="main"] a[href]')].some(itemLink)));
            try {
                if (detail.doc) {
                    const root = detail.doc.querySelector('main, [role="main"]') || detail.doc.body;
                    const result = purchases(root, id, preview.date);
                    if (!result.batch.length) incompleteOrders = true;
                    await publish(result.batch.length ? result.batch : preview.batch);
                } else {
                    await publish(preview.batch);
                    incompleteOrders = true;
                }
            } finally { detail.frame.remove(); }
        }
        pages += 1;
    }

    const signature = doc => orderLinks(doc).map(item=>item.id).join('|');
    const rangeSelectors = 'select[name*="year" i], select[name*="time" i], select[name*="range" i], select[aria-label*="date" i], select[aria-label*="year" i], select[data-testid*="date-filter" i]';
    const ready = doc => historyURL(doc.URL) && (orderLinks(doc).length || emptyOrders(doc) || challenge(doc));
    const accountVisible = doc => {
        if (challenge(doc)) return true;
        if (petSmart && accountURL(doc.URL)) {
            return petSection(doc) || [...doc.querySelectorAll('main h1, main h2, main nav, [role="main"] h1')]
                .some(element => /^(?:about you|my account|my profile)$/i.test(text(element.textContent)))
                || [...doc.querySelectorAll('main a[href], [role="main"] a[href]')]
                    .some(link => /^(?:about you|recent orders|order history)$/i.test(text(link.textContent))
                        && accountURL(link.getAttribute('href'), doc.URL));
        }
        return historyURL(doc.URL) && (ready(doc) || petAccountLinks(doc).length ||
            [...doc.querySelectorAll('main h1, [role="main"] h1, main h2')]
                .some(heading => /^(?:your orders|order history|my orders)$/i.test(text(heading.textContent))));
    };

    async function paginate(initial) {
        let doc = initial, frame = null;
        const seen = new Set();
        try {
            while (doc) {
                const key = doc.URL + '|' + signature(doc);
                if (seen.has(key)) throw new Error(`${store} repeated an order page.`);
                seen.add(key);
                await scanOrderPage(doc);
                const next = nextControl(doc, "orders");
                if (!next) {
                    if ([...doc.querySelectorAll(structuralPaginator)].some(control => {
                        const numbered = [...control.querySelectorAll('a[href], button')]
                            .filter(button => usable(button) && /^\d+$/.test(text(button.textContent)));
                        return numbered.length > 1 && !control.querySelector('[aria-current="page"], [aria-selected="true"], .active');
                    })) incompleteOrders = true;
                    return;
                }
                const href = navigationLink(next, doc, historyURL);
                if (href && href.href !== doc.URL) {
                    const following = await frameFor(href, ready);
                    frame?.remove();
                    frame = following.frame;
                    if (!following.doc) throw new Error(`${store} did not open the next order page.`);
                    doc = following.doc;
                } else {
                    const target = doc.defaultView?.frameElement;
                    const before = signature(doc);
                    next.click();
                    const changed = await until(() => {
                        try {
                            const loaded = target ? target.contentDocument : document;
                            return loaded && ready(loaded) && !challenge(loaded) && signature(loaded) !== before ? loaded : null;
                        } catch { return null; }
                    });
                    if (!changed) throw new Error(`${store} stopped before the next group of orders loaded.`);
                    doc = changed;
                }
            }
        } finally { frame?.remove(); }
    }

    async function scanOrders(initial, starting) {
        const ranges = [...initial.querySelectorAll(rangeSelectors)].flatMap((select,index) =>
            [...select.options].filter(option=>!option.disabled && option.value && !option.selected
                && /all|year|\b20\d{2}\b|month|day/i.test(text(option.textContent)))
                .map(option=>({index,value:option.value})));
        await paginate(initial);
        for (const choice of ranges) {
            const {frame, doc} = await frameFor(starting, ready);
            try {
                const filter = doc?.querySelectorAll(rangeSelectors)[choice.index];
                if (!filter) { incompleteOrders = true; continue; }
                const before = signature(doc);
                const link = historyURL(choice.value, doc.URL);
                if (link && link.href !== doc.URL) {
                    const selected = await frameFor(link, ready);
                    try {
                        if (selected.doc) await paginate(selected.doc);
                        else incompleteOrders = true;
                    } finally { selected.frame.remove(); }
                } else {
                    filter.value = choice.value;
                    filter.dispatchEvent(new Event('change', {bubbles:true}));
                    const changed = await until(() => {
                        const loaded = frame.contentDocument;
                        return loaded && ready(loaded) && !challenge(loaded) && signature(loaded) !== before ? loaded : null;
                    });
                    if (changed) await paginate(changed);
                    else incompleteOrders = true;
                }
            } finally { frame.remove(); }
        }
    }

    if (!await until(() => accountVisible(document)) || challenge(document)) {
        throw new Error(`${store} did not open the account after sign-in.`);
    }
    await bridge.postMessage({kind:'authenticated'});
    const verifiedPets = await scanPets();
    const current = historyURL(document.URL);
    const starting = current || [...document.querySelectorAll('a[href]')]
        .map(link => historyURL(link.getAttribute('href'), document.URL)).find(Boolean) || historyURL('/account/order-history/', document.URL);
    if (!starting) throw new Error(`${store} did not provide an order-history page.`);
    const orderView = current ? {frame:null, doc:await until(() => ready(document) && document)} : await frameFor(starting, ready);
    try {
        if (!orderView.doc || challenge(orderView.doc)) throw new Error(`${store} did not show a readable order history.`);
        await scanOrders(orderView.doc, starting);
    } finally {
        orderView.frame?.remove();
    }
    const coverage = incompleteOrders ? 'interrupted' : verifiedPets ? 'account_history' : 'profiles_unverified';
    return JSON.stringify({orders:[...entries.values()], coverage, pages:{orders: String(pages)}});
    """#
}
