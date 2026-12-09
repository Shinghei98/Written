import Foundation

enum ChewyAccountHistory {
    static let startURL = URL(string: "https://www.chewy.com/app/account/orderhistory")!

    static func allows(_ url: URL) -> Bool {
        guard url.scheme == "https", url.user == nil, url.password == nil,
              url.port == nil || url.port == 443, let host = url.host?.lowercased() else { return false }
        return host == "chewy.com" || host.hasSuffix(".chewy.com")
    }

    static func isOrderHistory(_ url: URL) -> Bool {
        allows(url) && url.host == startURL.host
            && ["/app/account/orderhistory", "/app/account/order-history", "/app/account/orders"].contains {
                url.path == $0 || url.path == $0 + "/"
            }
    }

    static let script = #"""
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
        return url && /^\/app\/account(?:\/|$)/i.test(url.pathname) ? url : null;
    };
    const historyURL = (href, base) => {
        const url = accountURL(href, base);
        return url && /^\/app\/account\/(?:order-?history|orders)\/?$/i.test(url.pathname) ? url : null;
    };
    const petURL = (href, base) => {
        const url = sameOriginURL(href, base);
        return url && /^\/app\/(?:account\/(?:my-?pets|pets|pet-?profiles?)|pet\/profiles?)(?:\/|$)/i.test(url.pathname) ? url : null;
    };
    const challenge = doc => doc.querySelector('input[type="password"], input[name*="captcha" i], form[action*="captcha" i]')
        || /^(?:access denied|robot check|verify you are human)$/i.test(text(doc.title));
    const emptyOrders = doc => /\b(?:no orders found|no order history|you (?:haven’t|haven't|have not) placed (?:any )?orders|no recent orders)\b/i
        .test(text(doc.querySelector('main')?.textContent || doc.body?.textContent));
    const emptyPets = doc => /\b(?:add your first pet|no pet profiles|no pets yet|you (?:don’t|don't|do not) have (?:any )?pets|you (?:haven’t|haven't|have not) added (?:any )?pets)\b/i
        .test(text(doc.querySelector('main')?.textContent || doc.body?.textContent));
    const usable = element => !element.disabled && !element.closest('[hidden], [inert], [aria-hidden="true"], [aria-disabled="true"]')
        && element.getClientRects().length;
    const orderLinks = doc => [...doc.querySelectorAll('main a[href], [role="main"] a[href], a[href*="order" i]')].flatMap(link => {
        if (link.closest('header, footer, nav, [role="navigation"]')) return [];
        const url = accountURL(link.getAttribute('href'), doc.URL);
        if (!url || !/^\/app\/account\/(?:order-?details?|order-?history|orders?)(?:\/|$)/i.test(url.pathname)) return [];
        const id = [...url.searchParams].find(([key]) => /^(order|orderid|orderno|ordernumber)$/i.test(key))?.[1]
            || url.pathname.match(/\/(?:order-?details?|order-?history|orders?)\/(?:details\/)?([A-Za-z0-9-]*\d[A-Za-z0-9-]*)\/?$/i)?.[1];
        return id && /^[A-Za-z0-9-]+$/.test(id) ? [{ link, url, id }] : [];
    });
    const itemLink = link => {
        const href = link.getAttribute('href') || '';
        return sameOriginURL(href)?.pathname.match(/\/dp\/(\d+)(?:\/|$)/i)?.[1] || null;
    };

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

    function petEntries(doc) {
        const result = [];
        const stableID = value => typeof value === 'number' || /^[A-Za-z0-9_-]+$/.test(value || '') ? String(value ?? '') : '';
        const scalar = value => typeof value === 'string' || typeof value === 'number' ? text(String(value)) : undefined;
        function add(record, trusted) {
            if (!record || typeof record !== 'object') return;
            const name = scalar(record.petName ?? record.name);
            const species = scalar(record.species?.name ?? record.species ?? record.animalType ?? record.petType ?? record.type);
            const breed = scalar(record.breed?.name ?? record.breed ?? record.breedName);
            if (!name || !(trusted || record.petName) || (!species && !breed && !record.petId && !record.petProfileId && !record.id)) return;
            const id = stableID(record.petId ?? record.petProfileId ?? record.id);
            const profile = {
                id: id || undefined, species, breed,
                birthday: scalar(record.birthDate ?? record.dateOfBirth ?? record.birthdate ?? record.birthday),
                age: scalar(record.age), sex: scalar(record.sex ?? record.gender),
                weight: scalar(record.weight?.value ?? record.weight ?? record.weightInPounds),
                weightUnit: scalar(record.weight?.unit ?? record.weightUnit ?? (record.weightInPounds ? 'lb' : undefined))
            };
            result.push({order:'', asin:'', title:name, date:'', petProfile:profile});
        }
        for (const element of doc.querySelectorAll('script[type="application/json"], script#__NEXT_DATA__')) {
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
        for (const card of doc.querySelectorAll('[data-testid*="pet-card" i], [data-qa*="pet-card" i], [data-testid*="pet-profile-card" i], [class*="pet-card" i], form')) {
            const name = text(card.querySelector('[data-testid*="pet" i][data-testid*="name" i], [data-qa*="pet" i][data-qa*="name" i]')?.textContent)
                || text(card.querySelector('input[name="petName"], input[name="name"]')?.value)
                || text(card.querySelector('h2, h3, h4')?.textContent);
            if (!name) continue;
            const fields = {};
            for (const label of card.querySelectorAll('dt, label')) {
                const key = text(label.textContent).toLowerCase().replace(/:$/, '');
                const names = {species:'species', 'pet type':'species', breed:'breed', birthday:'birthday', 'birth date':'birthday',
                    'date of birth':'birthday', age:'age', gender:'gender', sex:'sex', weight:'weight'};
                if (!names[key]) continue;
                const control = label.control;
                fields[names[key]] = control?.selectedOptions?.[0]?.textContent || control?.value || label.nextElementSibling?.textContent;
            }
            const link = [...card.querySelectorAll('a[href]')].map(a=>petURL(a.getAttribute('href'),doc.URL)).find(Boolean);
            const id = link?.searchParams.get('petId') || link?.pathname.match(/\/(?:pets|pet-?profiles?)\/(?:edit\/)?([\w-]*\d[\w-]*)\/?$/i)?.[1]
                || card.getAttribute('data-pet-id');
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
    const profileDetail = url => /\/(?:pets|pet-?profiles?)\/(?:edit\/)?[\w-]*\d[\w-]*\/?$|[?&]petId=/i.test(url.href);
    const petAccountLinks = doc => [...doc.querySelectorAll('a[href]')]
        .map(link => petURL(link.getAttribute('href'), doc.URL))
        .filter(url => url && /^\/app\/(?:account\/(?:my-?pets|pets|pet-?profiles?)|pet\/profiles?)\/?$/i.test(url.pathname)
            && !url.searchParams.has('action') && !profileDetail(url));
    async function scanPets() {
        const candidates = petAccountLinks(document);
        for (const path of ['/app/account/pets','/app/account/pet-profiles','/app/account/petprofile','/app/account/petprofiles']) {
            candidates.push(petURL(path, document.URL));
        }
        const tried = new Set();
        const petReady = page => petURL(page.URL) && (petEntries(page).length || emptyPets(page)
            || [...page.querySelectorAll('main a[href]')].some(a => {
                const url = petURL(a.getAttribute('href'), page.URL);
                return url && profileDetail(url);
            }));
        for (const url of candidates) {
            if (!url || tried.has(url.href)) continue;
            tried.add(url.href);
            let {frame, doc} = await frameFor(url, petReady);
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
                    const href = next.tagName === 'A' ? petURL(next.getAttribute('href'), doc.URL) : null;
                    if (href && href.href !== doc.URL) {
                        const following = await frameFor(href, petReady);
                        frame.remove();
                        frame = following.frame;
                        doc = following.doc;
                    } else {
                        const before = petSignature(doc);
                        next.click();
                        doc = await until(() => {
                            const loaded = frame.contentDocument;
                            return loaded && petReady(loaded) && !challenge(loaded) && petSignature(loaded) !== before ? loaded : null;
                        });
                    }
                    if (!doc) complete = false;
                }
                if (found) return complete;
            } finally { frame.remove(); }
        }
        return false;
    }

    function purchases(doc, card, id, fallbackDate) {
        const dateNode = card.querySelector('time, [data-testid*="order-date" i], [data-qa*="order-date" i]');
        const date = text(dateNode?.textContent || dateNode?.getAttribute('datetime'))
            || (text(card.textContent).match(/(?:order placed|order date|ordered on)\s*:?\s*([A-Z][a-z]+\.? \d{1,2}, \d{4}|\d{1,2}\/\d{1,2}\/\d{2,4})/i) || [])[1]
            || fallbackDate || '';
        const batch = [];
        for (const anchor of card.querySelectorAll('a[href*="/dp/"]')) {
            const productID = itemLink(anchor);
            if (!productID || anchor.closest('header, footer, nav, aside, [data-testid*="recommend" i]')) continue;
            const title = text(anchor.getAttribute('title') || anchor.textContent || anchor.querySelector('img')?.alt);
            if (!title || /^(?:reorder|buy again|see details|view product)$/i.test(title)) continue;
            const row = anchor.closest('[data-testid*="order-item" i], [data-qa*="order-item" i], [class*="order-item" i], li');
            const quantity = (text(row?.textContent).match(/\b(?:quantity|qty)\s*[:x]?\s*(\d+)/i) || [])[1];
            batch.push({order:id, asin:'', title, date, productID, quantity});
        }
        return {batch, date};
    }

    async function scanOrderPage(doc) {
        if (challenge(doc) || !historyURL(doc.URL)) throw new Error('Chewy did not open an order-history page.');
        const found = orderLinks(doc);
        if (!found.length && !emptyOrders(doc)) throw new Error('Chewy returned an unrecognized order list.');
        for (const {id,url,link} of found) {
            if (visitedOrders.has(id)) continue;
            visitedOrders.add(id);
            let card = link.closest('[data-testid*="order-card" i], [data-qa*="order-card" i], article, li');
            if (!card || !card.querySelector('a[href*="/dp/"]')) {
                card = link.parentElement;
                while (card?.parentElement && card.parentElement !== doc.body
                    && !found.some(other=>other.id !== id && card.parentElement.contains(other.link))) {
                    card = card.parentElement;
                }
            }
            const preview = purchases(doc, card || link, id, '');
            const detail = await frameFor(url, page => accountURL(page.URL) && !historyURL(page.URL)
                && page.querySelector('main a[href*="/dp/"], [role="main"] a[href*="/dp/"], [data-testid*="order-item" i]'));
            try {
                if (detail.doc) {
                    const root = detail.doc.querySelector('main, [role="main"]') || detail.doc.body;
                    const result = purchases(detail.doc, root, id, preview.date);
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
    const starting = historyURL(document.URL);
    const ready = doc => historyURL(doc.URL) && (orderLinks(doc).length || emptyOrders(doc) || challenge(doc));
    const accountVisible = doc => ready(doc) || petAccountLinks(doc).length ||
        [...doc.querySelectorAll('main h1, [role="main"] h1, main h2')]
            .some(heading => /^(?:your orders|order history|my orders)$/i.test(text(heading.textContent)));
    if (!starting || !await until(() => accountVisible(document)) || challenge(document)) {
        throw new Error('Chewy did not open Your Orders after sign-in.');
    }
    await bridge.postMessage({kind:'authenticated'});
    const verifiedPets = await scanPets();
    if (!await until(() => ready(document)) || challenge(document)) {
        throw new Error('Chewy did not show a readable order history.');
    }
    const ranges = [...document.querySelectorAll(rangeSelectors)].flatMap((select,index) =>
        [...select.options].filter(option=>!option.disabled && option.value && !option.selected
            && /all|year|\b20\d{2}\b|month|day/i.test(text(option.textContent)))
            .map(option=>({index,value:option.value})));

    async function paginate(initial) {
        let doc = initial, frame = null;
        const seen = new Set();
        try {
            while (doc) {
                const key = doc.URL + '|' + signature(doc);
                if (seen.has(key)) throw new Error('Chewy repeated an order page.');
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
                const href = next.tagName === 'A' ? historyURL(next.getAttribute('href'), doc.URL) : null;
                if (href && href.href !== doc.URL) {
                    const following = await frameFor(href, ready);
                    frame?.remove();
                    frame = following.frame;
                    if (!following.doc) throw new Error('Chewy did not open the next order page.');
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
                    if (!changed) throw new Error('Chewy stopped before the next group of orders loaded.');
                    doc = changed;
                }
            }
        } finally { frame?.remove(); }
    }

    await paginate(document);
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
                    return ready(loaded) && !challenge(loaded) && signature(loaded) !== before ? loaded : null;
                });
                if (changed) await paginate(changed);
                else incompleteOrders = true;
            }
        } finally { frame.remove(); }
    }
    const coverage = incompleteOrders ? 'interrupted' : verifiedPets ? 'account_history' : 'profiles_unverified';
    return JSON.stringify({orders:[...entries.values()], coverage, pages:{orders: String(pages)}});
    """#
}
