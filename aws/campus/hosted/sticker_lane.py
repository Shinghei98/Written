"""One synthetic sticker, using Written's real RPCs on a disposable Fargate database."""


def _checks(reply, stage):
    """Only known yes/no checks may leave the synthetic review. Never log model text."""
    import json
    names = {
        "screen": ("visual_facts_only", "one_pet", "usable_reference", "no_people_or_products"),
        "review": ("likeness", "clean_cutout", "watercolor", "abstract_style",
                   "readable_at_small_size", "landmark_matches", "same_series", "clean_print"),
    }
    if stage not in names:
        return {}
    try:
        text, = [p["text"] for m in reply["output"] if m.get("type") == "message"
                 for p in m["content"] if p.get("type") == "output_text"]
        obj = json.loads(text)
        return {k: obj[k] for k in names[stage] if type(obj.get(k)) is bool}
    except (ValueError, TypeError, AttributeError, KeyError, RecursionError):
        return {}


def _pet_replay(raw, path, payload, verify):
    """Use the original paid painting. Never send a second image request."""
    import base64
    if path != "/v1/images/generations" or payload.get("n") != 1 or not raw:
        raise RuntimeError("unexpected-call")
    verify()
    return {"data": [{"b64_json": base64.b64encode(raw).decode("ascii")}]}


def run_lane(lane, key, current, report, preview, *, saved_pet=None):
    import base64
    import os
    from uuid import uuid4

    import check
    import psycopg
    import rehearse
    import staging_art as art

    require = check.require
    require(lane in ("pet", "origin") and isinstance(key, str) and key == key.strip(), "lane")
    require(not any(k in os.environ for k in (*art._KEYS.values(), *art._FORBIDDEN,
                                               "WRITTEN_TEST_PASSWORD")), "ambient-credentials")
    pet = lane == "pet"
    if saved_pet is not None:
        require(pet and key and saved_pet, "invalid-replay")
    live = art._Pet if pet else art._Origin
    fixture = check.PetFixture if pet else check.CityFixture

    class Artist(live if key else fixture):
        requests = 0

        def _check(self, name, task, fields, photos, verify):
            # Compatibility for the pinned hosted image predating the text-only brief.
            if (pet and key and name == "pet_source" and not photos
                    and not task.startswith("This request is for a representative illustration from TEXT ONLY.")):
                task = """This request is for a representative illustration from TEXT ONLY.
No photograph is expected. Evaluate usable_reference as the sufficiency of the
written physical description for one animal. A species, specific breed and
clear coat colors or markings suffice. A category alone, ambiguous identity,
unsupported details or unsafe content must still fail. Apply every other
source check independently.\n""" + task
            return super()._check(name, task, fields, photos, verify)

        def _post(self, path, payload, *args):
            require(self.requests < 3 and current() is True, "expired-or-exhausted")
            stage = live.stages[self.requests]
            expected = live.image_path if stage == "paint" else "/v1/responses"
            require(path == expected and (stage != "paint" or payload.get("n") == 1), "unexpected-call")
            self.requests += 1
            if saved_pet is not None and stage == "paint":
                result = _pet_replay(saved_pet, path, payload, *args)
            else:
                result = super()._post(path, payload, *args)
            if key and stage == "paint":
                image, = result["data"]
                preview(base64.b64decode(image["b64_json"], validate=True))
            elif key:
                checks = _checks(result, stage)
                if checks:
                    report[stage + "Checks"] = checks
            return result

    artist = Artist(key or "fixture")
    if saved_pet is not None:
        artist.stages = ("screen", "review")
    report["calls"] = artist.calls if key else []
    owner, other, reply = uuid4(), uuid4(), uuid4()
    with rehearse.postgres() as dsn:
        with psycopg.connect(dsn, autocommit=True) as db:
            for sql in check.bootstrap():
                db.execute(sql)
            db.execute("insert into auth.users(id,email) values(%s,'other@example.invalid')", (other,))
        check.seed(dsn, owner, reply, None, None)
        if pet and key:
            # Simulate a detailed, description-only Chewy record. Keep the real
            # source filter, owner opt-in, screening and review gates unchanged.
            with psycopg.connect(dsn) as db:
                cur = db.execute("""update public.distilled_records
                    set detail='Dog · Pembroke Welsh Corgi',
                        extra='{"color":"Red and white coat with a white blaze, white chest and white paws"}'
                    where user_id=%s and source='chewy' and data_type='pet' and item_id='pet-1'""",
                    (owner,))
                require(cur.rowcount == 1, "missing-synthetic-pet")

        def call(sql, *args, who=owner):
            with check.session(dsn, "authenticated", who) as db:
                return check.scalar(db, sql, *args)

        if pet:
            def work():
                return check.pet_once(lambda: check.session(dsn, "pet_worker"), "fixture",
                                      artist, read=check.no_archive)

            def get(action="status", scope=None, who=owner):
                return call("select payload from api.pet_sticker(%s,%s,%s)", reply, action, scope, who=who)

            require(get() is None and not work(), "unadvertised")
            state = get()
            scope = state["scope"]
            require(state["state"] == "available" and get("request_v1") is None and not work(), "opt-in")
            for _ in range(2):
                require(get("request_v1", scope)["state"] == "pending", "request")
            require(work(), "pet-job")
            ready = get()
            require(ready["state"] == "ready" and ready["basis"] == "description", "pet-result")
            require(get(who=other) is None and get("request_v1", scope, other) is None
                    and get("remove", scope, other) is None, "pet-isolation")
            require(get("request_v1", scope) == ready and not work(), "pet-replay")
            png = base64.b64decode(ready["png"], validate=True)
            require(get("remove", scope)["state"] == "removed" and
                    get("request_v1", scope)["png"] is None and not work(), "pet-removal")
            report.update(optIn=True, removed=True)
        else:
            editions = check.Editions()

            def work():
                return check.process_one(lambda: check.session(dsn, "origin_worker"), editions, artist)

            def city(who=owner):
                return call("select payload from api.personality_origin_art(%s)", reply, who=who)

            save = "select payload from api.save_memory_hometown(%s,%s)"
            require(city() is None and editions.lookup(check.Place("St. Louis", "US")) is None, "uncached")
            call(save, "St. Louis", "US")
            require(city()["originArt"] is None and work(), "city-job")
            ready = city()
            require(ready["originSource"] == "user" and ready["originLandmark"], "city-result")
            png = base64.b64decode(ready["originArt"], validate=True)
            review = call("select payload from api.personality_claim_review(%s)", reply)
            require(review["ready"] and review["originArt"] == ready["originArt"], "review")
            call(save, "St. Louis", "US")
            require(city() == ready and city(other) is None and not work(), "city-replay-or-leak")
            call(save, None, None)
            require(city() is None and not work(), "city-clear")
            report.update(reused=True, cleared=True)
        require(artist.requests == 3 and current() is True, "incomplete-or-expired")
        art._validate(lane, png)
        report.update(readback=True, crossAccountDenied=True, duplicateSuppressed=True)
        return png
