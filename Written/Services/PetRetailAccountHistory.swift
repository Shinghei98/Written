import Foundation

enum PetRetailAccountHistory {
    static func downloadPortrait(at url: URL, source: OrderHistorySource) async -> SavedPetPortrait? {
        guard url.scheme == "https", url.port == nil || url.port == 443,
              url.user == nil, url.password == nil else { return nil }
        switch source {
        case .chewy:
            guard url.host == "image.chewy.com", url.path.hasPrefix("/catalog/petprofile/") else { return nil }
        case .petsmart:
            guard url.host == "storage.googleapis.com",
                  url.path.hasPrefix("/petm-code-petprofilephotos-p-gcs-public-us-vj90/profilepictures/") else { return nil }
        default: return nil
        }

        let settings = URLSessionConfiguration.ephemeral
        settings.httpShouldSetCookies = false
        settings.httpCookieStorage = nil
        settings.urlCredentialStorage = nil
        let session = URLSession(configuration: settings, delegate: PortraitDownloadDelegate(), delegateQueue: nil)
        defer { session.finishTasksAndInvalidate() }
        var request = URLRequest(url: url, timeoutInterval: 20)
        request.setValue("image/*", forHTTPHeaderField: "Accept")
        for _ in 0..<2 {
            guard !Task.isCancelled else { return nil }
            do {
                let (stream, result) = try await session.bytes(for: request)
                defer { stream.task.cancel() }
                guard let response = result as? HTTPURLResponse else { return nil }
                if response.statusCode == 429 || response.statusCode >= 500 { continue }
                let limit = SavedPetPortrait.byteLimit
                guard response.statusCode == 200, response.expectedContentLength <= limit else { return nil }
                // Content-Length can be absent or describe a compressed response.
                var data = Data()
                data.reserveCapacity(max(0, Int(response.expectedContentLength)))
                for try await byte in stream {
                    guard data.count < limit else { return nil }
                    data.append(byte)
                }
                return SavedPetPortrait.validated(data)
            } catch is CancellationError { return nil }
            catch { continue }
        }
        return nil
    }

    private final class PortraitDownloadDelegate: NSObject, URLSessionTaskDelegate {
        func urlSession(
            _ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
            newRequest request: URLRequest, completionHandler: @escaping @Sendable (URLRequest?) -> Void
        ) {
            completionHandler(nil)
        }
    }

    @MainActor
    static func configuration(for source: OrderHistorySource) -> WebHistoryImporter.Config {
        let isPetSmart = source == .petsmart
        let domain = isPetSmart ? "petsmart.com" : "chewy.com"
        let start = URL(string: isPetSmart ? "https://www.petsmart.com/account/about-you/"
                                         : "https://www.chewy.com/app/account/orderhistory")!
        let ready: Set<String> = isPetSmart ? ["/account", "/account/about-you", "/account/order-history", "/account/orders"]
            : ["/app/account/orderhistory", "/app/account/order-history", "/app/account/orders"]
        let landing: Set<String> = isPetSmart ? ["/"]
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
            isReady: { url in
                isStorefront(url) && (ready.contains(path(url))
                    || (source == .chewy && (path(url) == "/pet-portal" || path(url).hasPrefix("/pet-portal/"))))
            },
            redirect: { isStorefront($0) && landing.contains(path($0)) ? start : nil },
            script: script,
            allowsMainFrameURL: allows
        )
        config.scriptArguments = ["isPetSmart": isPetSmart, "isPetco": false]
        if isPetSmart {
            config.orderHistoryPage = URL(string: "https://www.petsmart.com/account/order-history")
            config.scriptArguments["usesOrderHistoryPage"] = true
        } else {
            config.petProfilesPage = URL(string: "https://www.chewy.com/pet-portal")
            config.orderHistoryPage = start
            config.scriptArguments["usesPetProfilesPage"] = true
        }
        return config
    }

    static let script = #"""
    const petSmart = typeof isPetSmart !== 'undefined' && isPetSmart;
    const petco = typeof isPetco !== 'undefined' && isPetco;
    const chewy = !petSmart && !petco;
    const onOrderHistory = typeof ordersOnly !== 'undefined' && ordersOnly;
    const store = petco ? 'Petco' : petSmart ? 'PetSmart' : 'Chewy';
    const accountPath = petco ? /^(?:\/shop\/en\/petcostore)?\/(?:my-?account|myprofile|myorderslist|account|order-?history|orders?|order-?details?)(?:\/|$)/i
        : petSmart ? /^\/account(?:\/|$)/i : /^\/app\/account(?:\/|$)/i;
    const historyPath = petco ? /^(?:\/shop\/en\/petcostore)?(?:\/(?:my-?account|account))?\/(?:myorderslist|order-?history|orders)\/?$/i
        : petSmart ? /^\/account\/(?:order-history|orders)\/?$/i
        : /^\/app\/account\/(?:order-?history|orders)\/?$/i;
    const petPath = petco ? /^(?:\/shop\/en\/petcostore)?(?:\/(?:my-?account|account))?\/(?:mypetprofile|editmypet|my-?pets|pets|pet-?profiles?)(?:\/|$)/i
        : petSmart ? /^\/account\/(?:about-you|my-?pets|pets|pet-?profiles?)(?:\/|$)/i
        : /^\/(?:app\/(?:account\/(?:my-?pets|pets|pet-?profiles?)|pet\/profiles?)|pet-portal)(?:\/|$)/i;
    const petListPaths = petco ? ['/mypetprofile','/my-pets','/mypets','/my-account/my-pets','/shop/en/petcostore/my-account/my-pets',
        '/shop/en/petcostore/my-pets','/shop/en/petcostore/pet-profiles'] : petSmart ? ['/account/about-you/']
        : ['/pet-portal','/app/account/pets','/app/account/pet-profiles','/app/account/petprofile','/app/account/petprofiles'];
    const orderListPaths = petco ? ['/myorderslist','/order-history','/orderhistory','/my-account/order-history',
        '/shop/en/petcostore/my-account/order-history','/shop/en/petcostore/order-history'] : ['/account/order-history/'];
    const productPath = petco ? /\/product\/([a-z0-9-]+)\/?$/i : petSmart ? /-(\d+)\.html\/?$/i : /\/dp\/(\d+)(?:\/|$)/i;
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
    const chewyPetID = url => chewy && url?.pathname.match(/^\/pet-portal\/(?:view|pets)\/(\d+)\/?$/i)?.[1];
    function chewyProfileTarget(doc) {
        if (!chewy) return null;
        const page = petURL(doc.URL);
        const id = chewyPetID(page);
        for (const control of doc.querySelectorAll('a[href], button, [role="button"]')) {
            if (!usable(control)) continue;
            const url = petURL(control.getAttribute('href'), doc.URL);
            if (chewyPetID(url) && /^\/pet-portal\/view\//i.test(url.pathname)) return {control, url};
            const label = text(control.getAttribute('aria-label') || control.innerText || control.textContent);
            if (id && /^\/pet-portal\/pets\//i.test(page.pathname) && /^pet profile(?:\s*[›→])?$/i.test(label)) {
                return {control, url: new URL(`/pet-portal/view/${id}`, page)};
            }
        }
        return null;
    }
    const challenge = doc => [...doc.querySelectorAll('input[type="password"], input[name*="captcha" i], form[action*="captcha" i]')]
        .some(element => !(petSmart || petco) || usable(element))
        || /^(?:access denied|robot check|verify you are human)$/i.test(text(doc.title));
    const main = doc => doc.querySelector('main, [role="main"]') || doc.body;
    const emptyOrders = doc => /\b(?:no orders found|no order history|you (?:haven’t|haven't|have not) placed (?:any )?orders|no recent orders|you have no orders)\b/i
        .test(text(main(doc)?.innerText));
    const emptyPets = doc => {
        const section = petSection(doc);
        if (/\b(?:add your first pet|no pet profiles|no pets yet|no pets have been added|you (?:don’t|don't|do not) have (?:any )?pets|you (?:haven’t|haven't|have not) added (?:any )?pets)\b/i
            .test(text((section || main(doc))?.innerText))) return true;
        return petco && new URL(doc.URL).pathname === '/mypetprofile'
            && text(section?.innerText) === 'Add a New Pet';
    };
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
                || ((petSmart || petco) && /\/order-?details?\/?$/i.test(url.pathname) && url.searchParams.get('id'))
                || url.pathname.match(/\/(?:order-?details?|order-?history|orders?)\/(?:details\/)?([A-Za-z0-9-]*\d[A-Za-z0-9-]*)\/?$/i)?.[1];
            if (id && /^[A-Za-z0-9-]+$/.test(id) && !found.has(id)) found.set(id, {link, url, id});
        }
        if (petSmart || petco) for (const card of doc.querySelectorAll(orderCard)) {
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
                const {portraitURL, ...summary} = entry;
                entries.set(identity, summary);
                added.push(entry);
            }
        }
        await bridge.postMessage({kind:'orders', orders:added});
    }

    const petCard = '[data-testid*="pet-card" i], [data-qa*="pet-card" i], [data-testid*="pet-profile-card" i], [class*="pet-card" i], [data-pet-id]'
        + (petco ? ', [class*="pet-profile-list-styled__PetCard"]' : '');
    function petSection(doc) {
        if (!(petSmart || petco)) return null;
        const area = doc.querySelector('[data-testid*="furry-family" i], [data-qa*="furry-family" i], [id*="furry-family" i]'
            + (petSmart ? ', .my-pets-section' : ', [class*="pet-profile-list-styled__Container"]'));
        if (area) return area;
        const heading = [...doc.querySelectorAll('h1, h2, h3, h4, [role="heading"]')]
            .find(element => /^(?:my furry family|my pets|pet profiles)$/i.test(text(element.textContent)));
        return heading?.closest('section, [role="region"], article') || heading?.parentElement?.parentElement || null;
    }

    function petEntries(doc, scope = doc) {
        const result = [];
        const stableID = value => typeof value === 'number' || /^[A-Za-z0-9_-]+$/.test(value || '') ? String(value ?? '') : '';
        const scalar = value => typeof value === 'string' || typeof value === 'number' ? text(String(value)) : undefined;
        const boolean = value => typeof value === 'boolean' ? value : undefined;
        function add(record, trusted) {
            if (!record || typeof record !== 'object') return;
            const name = scalar(record.petName ?? record.name);
            const species = scalar(record.species?.name ?? record.species ?? record.animalType ?? record.petType ?? record.type);
            const breeds = Array.isArray(record.breeds) ? record.breeds.map(breed => scalar(breed?.name ?? breed)).filter(Boolean) : [];
            const breed = scalar(record.breed?.name ?? record.breed ?? record.breedName) || (breeds.length ? breeds.join(', ') : undefined);
            if (!name || !(trusted || record.petName) || (!species && !breed && !record.petId && !record.petProfileId
                && !record.id && !record.birthday && !record.gotchaDay)) return;
            const id = stableID(record.petId ?? record.petProfileId ?? record.id);
            const profile = {
                id: id || undefined, species, breed,
                birthday: scalar(record.birthDate ?? record.dateOfBirth ?? record.birthdate ?? record.birthday),
                age: scalar(record.age), sex: scalar(record.sex ?? record.gender),
                weight: scalar(record.weight?.value ?? record.weight ?? record.weightInPounds),
                weightUnit: scalar(record.weight?.unit ?? record.weightUnit ?? (record.weightInPounds ? 'lb' : undefined)),
                gotchaDay: scalar(record.gotchaDay ?? record.gotchaDate ?? record.adoptionDate ?? record.adoptedDate),
                color: scalar(record.color),
                mixedBreed: boolean(record.mixedBreed ?? record.isMixedBreed ?? (breeds.length > 1 ? true : undefined)),
                spayedOrNeutered: boolean(record.spayedOrNeutered ?? record.isSpayedNeutered)
            };
            result.push({order:'', asin:'', title:name, date:'', petProfile:profile});
        }
        const petcoProfilePath = petco && /^\/(?:mypetprofile|editmypet)\/?$/i.test(new URL(doc.URL).pathname);
        const structuredProfiles = petcoProfilePath ? [] : scope.querySelectorAll('script[type="application/json"], script#__NEXT_DATA__');
        for (const element of structuredProfiles) {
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
        const route = petURL(doc.URL);
        if (scope === doc && chewyPetID(route) && /^\/pet-portal\/view\//i.test(route.pathname)) {
            const lines = (main(doc)?.innerText || '').split('\n').map(text).filter(Boolean);
            const start = lines.findIndex(line => /^pet details$/i.test(line));
            const fields = {};
            const labels = {name:'name', 'pet type':'species', species:'species', breed:'breed', breeds:'breed', sex:'sex',
                weight:'weight', birthday:'birthday', 'adoption date':'gotchaDay', 'gotcha day':'gotchaDay'};
            for (let index = start + 1; start >= 0 && index < lines.length - 1; index++) {
                if (/^(?:health details|veterinarian)$/i.test(lines[index])) break;
                const key = labels[lines[index].toLowerCase()];
                const value = lines[index + 1];
                if (key && !labels[value.toLowerCase()] && !/^(?:[—–-]+|edit|not added yet|not provided|not set)$/i.test(value)) fields[key] = value;
            }
            const weight = fields.weight?.match(/^(\d+(?:\.\d+)?)\s*(lbs?|kg)$/i);
            if (weight) [fields.weight, fields.weightUnit] = [weight[1], /^lb/i.test(weight[2]) ? 'lb' : 'kg'];
            if (/^(?:spayed|neutered)\b/i.test(fields.sex || '')) fields.spayedOrNeutered = true;
            if (fields.name) add({id:chewyPetID(route), ...fields}, true);
        }
        const cards = [...container.querySelectorAll(petCard + ', form')];
        if (scope !== doc) cards.push(scope);
        for (const card of cards) {
            const petName = card.querySelector('input[name="petName" i], input[id*="pet-name" i]');
            if ((petSmart || petco) && container === doc && card.matches('form') && !petName && scope === doc) continue;
            const name = text(card.querySelector('[data-testid*="pet" i][data-testid*="name" i], [data-qa*="pet" i][data-qa*="name" i]')?.textContent)
                || text(petName?.value || card.querySelector('input[name="name" i]')?.value)
                || text(card.querySelector('h2, h3, h4, h5, h6')?.textContent);
            if (!name) continue;
            const fields = {};
            for (const label of card.querySelectorAll('dt, label')) {
                const labelText = text(label.textContent).toLowerCase();
                const key = labelText.replace(/\s*\([^)]*\)$/, '').replace(/:$/, '');
                const names = {species:'species', 'pet type':'species', breed:'breed', birthday:'birthday', 'birth date':'birthday',
                    'date of birth':'birthday', age:'age', gender:'gender', sex:'sex', weight:'weight', 'weight unit':'weightUnit',
                    'gotcha day':'gotchaDay', 'gotcha date':'gotchaDay', 'adoption date':'gotchaDay', color:'color',
                    'mixed breed':'mixedBreed', 'spayed or neutered':'spayedOrNeutered'};
                if (!names[key]) continue;
                const control = label.control;
                fields[names[key]] = control?.type === 'checkbox' ? control.checked
                    : control?.selectedOptions?.[0]?.textContent || control?.value || label.nextElementSibling?.textContent;
                if (key === 'weight' && /\(lbs?\)$/.test(labelText)) fields.weightUnit = 'lb';
            }
            const link = [...card.querySelectorAll('a[href]')].map(a=>petURL(a.getAttribute('href'),doc.URL)).find(Boolean);
            const id = link?.searchParams.get('petId') || link?.pathname.match(/\/(?:pets|pet-?profiles?)\/(?:edit\/)?([\w-]*\d[\w-]*)\/?$/i)?.[1]
                || (petco && petName && new URL(doc.URL).searchParams.get('petId'))
                || card.getAttribute('data-pet-id');
            for (const input of card.querySelectorAll('input[name], select[name]')) {
                const field = {pettype:'species', species:'species', breed:'breed', birthdate:'birthday', birthday:'birthday',
                    dateofbirth:'birthday', gotchaday:'gotchaDay', adoptiondate:'gotchaDay', gender:'gender', sex:'sex',
                    weight:'weight', weightunit:'weightUnit', ...(petco ? {petbreed:'breed'} : {})}[input.name.toLowerCase().replace(/[-_]/g, '')];
                if (input.type === 'radio' && !input.checked) continue;
                if (field && !fields[field]) fields[field] = input.selectedOptions?.[0]?.textContent || input.value;
            }
            if (petco && card.matches('[class*="pet-profile-list-styled__PetCard"]')) {
                for (const line of (card.innerText || '').split('\n')) {
                    const value = line.match(/^\s*(Type|Breed|Birthday):\s*(.+)$/i);
                    if (value) fields[{type:'species', breed:'breed', birthday:'birthday'}[value[1].toLowerCase()]] = text(value[2]);
                }
            }
            if (petco && petName) {
                const [year, month, day] = ['Year','Month','Day'].map(part => Number(card.querySelector(`select[name="petDob${part}"]`)?.selectedOptions?.[0]?.textContent));
                if (year && month && day) fields.birthday = `${year}-${String(month).padStart(2,'0')}-${String(day).padStart(2,'0')}`;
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
    const profileDetail = url => /\/(?:pets|pet-?profiles?)\/(?:edit\/)?[\w-]*\d[\w-]*\/?$|[?&]petId=/i.test(url.href)
        || Boolean(chewyPetID(url) && /^\/pet-portal\/view\//i.test(url.pathname));
    const petAccountLinks = doc => [...doc.querySelectorAll('a[href]')]
        .map(link => petURL(link.getAttribute('href'), doc.URL))
        .filter(url => url && (petco ? petPath : petSmart ? /^\/account\/(?:about-you|my-?pets|pets|pet-?profiles?)\/?$/i
            : /^\/(?:app\/(?:account\/(?:my-?pets|pets|pet-?profiles?)|pet\/profiles?)|pet-portal)\/?$/i).test(url.pathname)
            && !url.searchParams.has('action') && !profileDetail(url));
    const petActionLabel = button => text(button.getAttribute('aria-label') || button.textContent);
    function savedPortraitURL(image) {
        if (!image) return undefined;
        // Only use renditions the retailer actually advertised.
        const alternatives = (image.getAttribute('srcset') || '').split(/\s*,\s*(?=https?:|\/)/)
            .map(candidate => candidate.trim().match(/^(\S+)\s+(\d+(?:\.\d+)?)[wx]$/))
            .filter(Boolean).sort((first, second) => Number(second[2]) - Number(first[2]));
        try {
            const value = alternatives[0]?.[1] || image.currentSrc || image.getAttribute('src');
            if (!value) return undefined;
            const url = new URL(value, image.ownerDocument.URL);
            return url.protocol === 'https:' && !url.username && !url.password ? url.href : undefined;
        } catch { return undefined; }
    }

    function smartPortraitURL(dialog) {
        const url = savedPortraitURL(dialog.querySelector('img.pet-avatar-image--uploaded:not(.pet-avatar-image--default)'));
        return url?.startsWith('https://storage.googleapis.com/petm-code-petprofilephotos-p-gcs-public-us-vj90/profilepictures/')
            ? url : undefined;
    }

    function chewyPortraitURL(scope, minimumWidth = 0) {
        const images = [...scope.querySelectorAll('img')].filter(image =>
            image.getBoundingClientRect().width >= minimumWidth && !image.closest('[hidden], [aria-hidden="true"]'));
        const assets = new Map();
        for (const image of images) {
            const sources = [savedPortraitURL(image), image.currentSrc, image.getAttribute('src')];
            for (const source of sources) {
                if (!source) continue;
                try {
                    const url = new URL(source, image.ownerDocument.URL);
                    if (url.origin !== 'https://image.chewy.com' || url.username || url.password) continue;
                    const asset = url.pathname.match(/^\/catalog\/petprofile\/(\d+\/[a-f0-9]{32})[._/-]/i)?.[1];
                    if (asset && !assets.has(asset)) assets.set(asset, url.href);
                } catch { continue; }
            }
        }
        return assets.size === 1 ? [...assets.values()][0] : undefined;
    }

    function chewyOverviewPortrait(link) {
        for (let area = link.parentElement; area && area !== link.ownerDocument.body; area = area.parentElement) {
            const portrait = chewyPortraitURL(area, 80);
            if (portrait) return portrait;
        }
        return undefined;
    }

    const petEditButtons = doc => [...(petSection(doc)?.querySelectorAll('button, [role="button"]') || [])]
        .filter(button => usable(button) && !/\b(?:add|delete|remove|save|new|memorial|close|cancel)\b/i.test(petActionLabel(button))
            && (button.closest(petCard) || button.getAttribute('aria-haspopup') === 'dialog'
                || /\b(?:edit|view)\b.*\b(?:pet|profile)\b/i.test(petActionLabel(button))));

    async function readPetDialogs(doc, details) {
        const opened = new Set();
        const dialogs = () => [...doc.querySelectorAll('dialog[open], [role="dialog"]'
            + (petSmart ? ', form.my-pet-form' : ''))].filter(usable);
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
                if (petSmart && pets.length === 1) pets[0].portraitURL = smartPortraitURL(dialog);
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

    async function scanChewyPortal(frame, first) {
        const current = () => frame ? frame.contentDocument : first;
        const choices = doc => {
            const controls = 'button, [role="menuitem"], [role="option"], a[href]';
            const label = node => text(node.getAttribute('aria-label') || node.innerText);
            const addPet = [...doc.querySelectorAll(controls)].find(node => usable(node) && /^(?:\+\s*)?add a pet$/i.test(label(node)));
            if (!addPet) return null;
            for (let area = addPet.parentElement; area && area !== main(doc); area = area.parentElement) {
                const pets = [...area.querySelectorAll(controls)].filter(node => node !== addPet && node.getClientRects().length
                    && !node.closest('[hidden], [inert], [aria-hidden="true"]')
                    && label(node) && !/^(?:(?:\+\s*)?add a pet|close(?: menu)?|[×✕]|pet profile(?:\s*[›→])?|add .+photo)$/i.test(label(node))
                    && !node.querySelector(controls));
                if (pets.length) return pets;
            }
            return null;
        };
        const switcher = doc => {
            const profile = chewyProfileTarget(doc)?.control;
            for (let area = profile?.parentElement; area && area !== doc.body; area = area.parentElement) {
                const button = [...area.querySelectorAll('button, [role="button"]')].find(node => {
                    if (!usable(node) || node.closest('header, footer, nav') || /add|photo|edit/i.test(petActionLabel(node))) return false;
                    return /(?:select|switch|choose|change|all)\s+(?:a\s+)?pets?/i.test(petActionLabel(node))
                        || Boolean(node.querySelector('img') && (node.hasAttribute('aria-expanded') || !text(node.innerText)));
                });
                if (button) return button;
            }
            return null;
        };
        const menu = async doc => {
            const open = choices(doc);
            if (open) return open;
            const button = switcher(doc);
            if (!button) return null;
            button.click();
            return until(() => choices(doc));
        };
        const seen = new Map();
        async function capture(doc) {
            const target = chewyProfileTarget(doc);
            const url = target?.url;
            const id = chewyPetID(url);
            if (!id || seen.has(id)) return Boolean(id);
            const loaded = await frameFor(url, page => petEntries(page).some(row => row.petProfile.id === id));
            try {
                const detail = loaded.doc && petEntries(loaded.doc).find(row => row.petProfile.id === id);
                if (!detail) return false;
                // Match inside the active pet's profile. Chewy's CDN groups images
                // by account and can render several sizes of the same portrait.
                detail.portraitURL = chewyOverviewPortrait(target.control)
                    || await until(() => chewyPortraitURL(loaded.doc), 4) || undefined;
                for (let area = target.control.parentElement; area && area !== doc.body && !detail.petProfile.age; area = area.parentElement) {
                    const summary = area.innerText || '';
                    if (summary.includes(detail.title)) detail.petProfile.age = summary.match(/\b\d+\s+(?:yr|mo|year|month)s?\s+old\b/i)?.[0];
                }
                await publish([detail]);
                seen.set(id, detail.title);
                return true;
            } finally { loaded.frame.remove(); }
        }
        let doc = first;
        let complete = await capture(doc);
        const firstMenu = await menu(doc);
        if (!firstMenu) return false;
        for (let index = 0; index < firstMenu.length; index++) {
            const options = await menu(doc);
            const choice = options?.[index];
            if (!choice || options.length !== firstMenu.length) return false;
            const previous = chewyProfileTarget(doc)?.url;
            const chosen = text(choice.innerText) === seen.get(chewyPetID(previous))
                || choice.matches('[aria-current="true"], [aria-selected="true"], [aria-checked="true"]');
            if (chosen) continue;
            if (!usable(choice)) return false;
            choice.click();
            const active = await until(() => {
                const loaded = current();
                if (!loaded || challenge(loaded)) return null;
                const target = chewyProfileTarget(loaded);
                return target && target.url.href !== previous?.href ? loaded : null;
            });
            if (!active) return false;
            doc = active;
            if (!await capture(doc)) complete = false;
        }
        return complete && seen.size === firstMenu.length;
    }

    async function scanPets() {
        const candidates = [...petAccountLinks(document), ...petListPaths.map(path => petURL(path, document.URL))];
        const tried = new Set();
        const petReady = page => (petURL(page.URL) || ((petSmart || petco) && page === document && petSection(page)))
            && (chewyProfileTarget(page) || petEntries(page).length || emptyPets(page) || petEditButtons(page).length
            || [...page.querySelectorAll('main a[href]')].some(a => {
                const url = petURL(a.getAttribute('href'), page.URL);
                return url && profileDetail(url);
            }));
        if (petReady(document)) candidates.unshift(new URL(document.URL));
        for (const url of candidates) {
            if (!url || tried.has(url.href)) continue;
            tried.add(url.href);
            let {frame, doc} = url.href === document.URL && petReady(document)
                ? {frame:null, doc:document} : await frameFor(url, petReady);
            const visited = new Set();
            let found = false, complete = true;
            try {
                if (doc && chewyProfileTarget(doc)) return await scanChewyPortal(frame, doc);
                while (doc) {
                    const key = doc.URL + '|' + petSignature(doc);
                    if (visited.has(key)) return false;
                    visited.add(key);
                    const cards = petEntries(doc);
                    const details = [];
                    const profileLinks = petco && petSection(doc) ? petSection(doc).querySelectorAll('a[href]')
                        : doc.querySelectorAll('main a[href], [role="main"] a[href]');
                    const links = new Map([...profileLinks].flatMap(anchor => {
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
                    if ((petSmart || petco) && !await readPetDialogs(doc, details)) complete = false;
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
        const unlinked = petSmart || petco ? [...card.querySelectorAll(itemNodes)].filter(row =>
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
        if (petco && (accountURL(doc.URL) || petURL(doc.URL))) {
            return ready(doc) || petSection(doc) || petAccountLinks(doc).length
                || [...doc.querySelectorAll('main a[href], [role="main"] a[href]')]
                    .some(link => historyURL(link.getAttribute('href'), doc.URL));
        }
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
        if (petco && new URL(starting.href).pathname.replace(/\/$/, '') === '/myorderslist') {
            await paginate(initial);
            await scanPetcoDateRanges(initial);
            return;
        }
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

    async function scanPetcoDateRanges(doc) {
        const trigger = () => [...doc.querySelectorAll('button[data-testid="date-filters"]')].find(usable);
        const dateLabel = /^(?:(?:past|last) \d+ (?:days?|months?|years?)|20\d{2}|all(?: time| dates| orders)?)$/i;
        const label = control => text(control?.textContent);
        const dateControls = 'li, [role="option"], [role="menuitem"], button, [data-testid^="past-"], [data-testid^="20"]';
        const menu = () => [...doc.querySelectorAll(dateControls)]
            .filter(option => !option.matches('[data-testid="date-filters"]') && usable(option) && dateLabel.test(label(option)));
        async function openMenu() {
            if (menu().length) return menu();
            const button = await until(trigger);
            if (!button) throw new Error('Petco did not show its order-date filter.');
            button.click();
            return until(() => menu().length && menu());
        }
        const selected = label(await until(trigger));
        const options = await openMenu();
        if (!options) {
            const dateControlsFound = [...doc.querySelectorAll('[data-testid], select, [role]')]
                .filter(control => /^(?:past-\d+-days?|20\d\d|date-filters)$/i.test(control.getAttribute('data-testid') || '')
                    || dateLabel.test(label(control)))
                .map(control => `${control.tagName}:${usable(control) ? 'visible' : 'hidden'}`).slice(0, 12).join(',');
            throw new Error(`Petco did not show its order date ranges (${dateControlsFound || 'no date controls'}).`);
        }
        const ranges = new Set(options.map(label).filter(title => title !== selected));
        for (const title of ranges) {
            const controls = await openMenu();
            const option = controls?.find(item => label(item) === title);
            const list = [...doc.querySelectorAll('[class*="index-styled__ListContainer"]')].find(usable);
            const parent = list?.parentElement;
            if (!option || !parent) {
                throw new Error('Petco did not open an available order date range.');
            }
            let changed = false;
            const observer = new doc.defaultView.MutationObserver(records => {
                if (records.some(record => list.contains(record.target) || !parent.contains(list))) changed = true;
            });
            observer.observe(parent, {childList:true, subtree:true, characterData:true});
            try {
                const popup = option.closest('[class*="index-styled__PopupContainer"]');
                if (popup) {
                    const radioID = option.closest('label')?.getAttribute('for');
                    const radio = radioID && doc.getElementById(radioID);
                    if (radio?.type !== 'radio' || !popup.contains(radio)) {
                        throw new Error('Petco did not show a radio button for the order-date filter.');
                    }
                    radio.click();
                    const apply = await until(() => {
                        const button = popup.querySelector('button[data-testid="apply-button"]');
                        return button && usable(button) ? button : null;
                    });
                    if (!apply) throw new Error('Petco did not show an Apply button for the order-date filter.');
                    apply.click();
                } else {
                    option.click();
                }
                const loaded = await until(() => changed && label(trigger()) === title
                    && !challenge(doc) && (orderLinks(doc).length || emptyOrders(doc)));
                if (!loaded) throw new Error(`Petco did not finish loading orders for ${title}.`);
                await paginate(doc);
            } finally { observer.disconnect(); }
        }
    }

    if (typeof readingPetProfiles !== 'undefined' && readingPetProfiles) {
        const portal = await until(() => chewyProfileTarget(document) || emptyPets(document) || challenge(document));
        const verified = Boolean(portal && !challenge(document) && await scanPets());
        return JSON.stringify({openOrderHistory: verified});
    }
    if (!await until(() => onOrderHistory ? ready(document) : accountVisible(document)) || challenge(document)) {
        throw new Error(`${store} did not open the account after sign-in.`);
    }
    let verifiedPets;
    if (onOrderHistory) {
        verifiedPets = typeof verifiedPetProfiles !== 'undefined' && verifiedPetProfiles;
    } else {
        await bridge.postMessage({kind:'authenticated'});
        if (typeof usesPetProfilesPage !== 'undefined' && usesPetProfilesPage) {
            return JSON.stringify({openPetProfiles: true});
        }
        verifiedPets = await scanPets();
        if (typeof usesOrderHistoryPage !== 'undefined' && usesOrderHistoryPage) {
            return JSON.stringify({openOrderHistory: verifiedPets});
        }
    }
    const current = historyURL(document.URL);
    let starting = current;
    let orderView = current ? {frame:null, doc:await until(() => ready(document) && document)} : null;
    if (!current) {
        const candidates = new Map([...document.querySelectorAll('a[href]')]
            .map(link => historyURL(link.getAttribute('href'), document.URL))
            .concat(orderListPaths.map(path => historyURL(path, document.URL)))
            .filter(Boolean).map(url => [url.href, url]));
        for (const candidate of candidates.values()) {
            const view = await frameFor(candidate, ready);
            if (view.doc) {
                starting = candidate;
                orderView = view;
                break;
            }
            view.frame.remove();
        }
    }
    if (!starting) throw new Error(`${store} did not provide an order-history page.`);
    try {
        if (!orderView?.doc || challenge(orderView.doc)) throw new Error(`${store} did not show a readable order history.`);
        await scanOrders(orderView.doc, starting);
    } finally {
        orderView?.frame?.remove();
    }
    const coverage = incompleteOrders ? 'interrupted' : verifiedPets ? 'account_history' : 'profiles_unverified';
    return JSON.stringify({orders:[...entries.values()], coverage, pages:{orders: String(pages)}});
    """#
}
