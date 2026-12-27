"""Pre-run synthetic assertions and reconstruction from one sealed synthetic stream."""
from copy import deepcopy
from itertools import combinations_with_replacement, product
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import test_delivery_isolated as unit
import test_delivery_isolated_directory as sample
from test_delivery_isolated_observations import RecheckingStream, Stream, VERSION, raw, settings, ui, a, fixture_reply
from delivery.common import Blocked, canonical, decode, fingerprint, require, sha256
from isolated import business, directory, observations, scenarios


def definition(n):
    key = "example-" + str(n)
    name, params = scenarios.recipe(n, fingerprint(key))
    return dict(stable_id=key, logical_key="unit-"+str(n), probe=name, parameters=params)


def read(stream):
    return business.recompute(definition=definition(stream.n), raw=raw(stream.rows),
                              key=stream.key, result=stream.result, site=stream.site)


def synthetic_entry():
    # A complete synthetic predicate packet, built without a stream or a runtime.
    return dict(schema=business.SCHEMA, binding=fingerprint(definition(2)), record_only=None, checks={
        "principal": "admin", "database": True, "location": True, "entry.attached": True,
        "entry.before": "none", "entry.clicked": "picker", "entry.after": "paged",
        "entry.expanded": False, "entry.no-members": True, "entry.single": True, "entry.source": True,
    })


def synthetic_packet(d):
    schema = business.predicates_for(definition=d)
    return dict(schema=schema["schema"], binding=schema["binding"], record_only=None,
                checks={k: v[0] for k, v in schema["checks"].items()})


def retain(packet, *relations):
    scope = dict(inspector=fingerprint("synthetic-inspector"), basis=fingerprint("synthetic-basis"),
                 binding=packet["binding"], relations=sorted(relations))
    return dict(packet, record_only=scope, checks={k: v for k, v in packet["checks"].items() if k not in relations})


def geometry(box, slot=None, *, clips=None, probes=None):
    x, y, width, height = box[2:]
    return [slot, clips or [], [True]*4 if probes is None else probes,
            list(map(str, [x, y, x+width, y+height]))]


def panel(expanded, count):
    return dict(id="input-panel", owned=True, expanded="true" if expanded else "false",
                filter="", selection="", selected=[], focus="body", port=None, rows=[True]*count,
                point=None, wheel=None, fallback=None, prefix=False, copies=[])


def member_frame(s, frame, *, shown=True, hit=True, disabled=False, marker=""):
    name = ui.APPROVER+"option-"+str(s.db["people"][0])
    label = marker+"Person "+s.cat.key+"a · "+s.cat.account("a")+"@example.com · Representative"
    for target in (ui.APPROVER+"select", name):
        button = target != name
        frame["boxes"].append([target, False if button else disabled, 8, 12, 90, 18])
        frame["surfaces"].append([target, "visible" if button or shown else "hidden", button or hit, None])
        frame["signals"]["details"].append([target, "combobox" if button else "option",
                                              None, None, None, 90, 90, 18, 18, geometry(frame['boxes'][-1])])
    frame["signals"].update(approver=[True, True], panel=panel(True, 1), members=[[name, shown, label, 1]])
    frame["selected"] = label  # Wrapper textContent includes its popup descendants.
    frame["choices"] = [label]
    frame["fullChoices"] = [label]
    return frame


def notice(frame, *, clips=None, role=None):
    hints = frame["signals"]["hints"]
    key = "notice-"+str(len(hints))
    box = [key, False, 5, 3, 70, 18]
    hints.append(len(frame["boxes"]))
    frame["boxes"].append(box)
    frame["surfaces"].append([key, "visible", True, None])
    frame["signals"]["details"].append([key, role, None, None, None, 70, 70, 18, 18,
                                           geometry(box, clips=clips)])


def hint_node(frame, name, text, *, role=None, clips=()):
    i = len(frame["boxes"])
    box = [name, False, 3, 57+i*20, 60, 15]
    frame["boxes"].append(box)
    frame["surfaces"].append([name, "visible", True, None])
    frame["signals"]["details"].append([name, role, None, None, None, 60, 60, 15, 15,
                                         geometry(box, clips=list(clips))])
    return [name, True, text, i]


def hint_queries(frame, *, messages=(), alerts=(), diagnostic=None, following=None, adjacent=None):
    items = [node for node, tag, direct in messages]
    refs = items + list(alerts) + [row for row in (diagnostic, following) if row]
    frame["signals"].update(messages=[r[:3] for r in items], alerts=[r[:3] for r in alerts],
                            message_nodes=[[tag, direct] for node, tag, direct in messages],
                            candidate_alert=adjacent, diagnostic=diagnostic and diagnostic[:3],
                            following=following and following[:3], hints=[r[3] for r in refs])
    frame.update(diagnostics=diagnostic and diagnostic[2], errors=[r[2] for r in alerts if r[3] is not None][:25])


def list_tree(frame, parents, *, first="list", owner="menu", aliases=None, gaps=(), wrapper=0, copies=(), popup="popup",
              other_lists=()):
    """Project one small synthetic tree. Integers denote boxes, strings denote unboxed elements."""
    d = frame["signals"]
    ids = {node: i for i, (node, _) in enumerate(parents, 1)}
    assert len(ids) == len(parents)
    options = {detail[9][0]: i for i, detail in enumerate(d["details"])}
    roots = ["menu", first, owner, wrapper if d["panel"] else None,
             popup if d["panel"] and d["panel"]["owned"] else None]
    slots = [*range(len(frame["boxes"])), *copies, *(options.get(j, "d"+str(j)) for j in range(len(d["options"]))),
             *(r[3] if r[3] is not None else "m"+str(j) for j, r in enumerate(d["members"])),
             *(n if n is not None else (aliases or {}).get(j, "h"+str(j)) for j, n in enumerate(d["hints"]))]
    named = {"menu", owner, *slots[:len(slots)-len(d["hints"])]}
    notices = [*d["messages"], *d["alerts"], *(r for r in (d["diagnostic"], d["following"]) if r)]
    hints = slots[len(slots)-len(notices):]
    for row, node in zip(notices, hints):
        if row[0] is None:
            named.discard(node)
        else:
            named.add(node)
    lists = {"list", "popup", *other_lists} | {i for i, row in enumerate(d["details"]) if row[1] == "listbox"}
    count = len(d["messages"])
    messages, warnings = set(hints[:count]), set(hints[count:count+len(d["alerts"])])
    inside = set()
    for n, p in parents:
        if p == "menu" or p in inside:
            inside.add(n)
    d["list_refs"] = [[ids[n] if n is not None else 0 for n in roots+slots],
                      [[ids.get(p, 0)*(-1 if n in gaps else 1),
                        (n in named)+2*(n in lists)+4*(n in messages)+8*(n in warnings)] for n, p in parents],
                      [ids[n] for n, _ in parents if n in inside and n in lists]]


def list_page(frame, *, gaps=()):
    """A menu with list rows and a possible direct loading message."""
    d = frame["signals"]
    rows = {detail[9][0]: i for i, detail in enumerate(d["details"])}
    ordered = [rows.get(j, "d"+str(j)) for j in range(len(d["options"]))]
    if d["loading"]:
        ordered.append("h0" if d["hints"][0] is None else d["hints"][0])
    others = [i for i in range(len(frame["boxes"])) if i not in ordered]
    list_tree(frame, [(n, None) for n in others] + [("menu", None), ("list", "menu")]
              + [(n, "list") for n in ordered], gaps=gaps)


def loading_frame(frame, visible=True):
    for d in frame["signals"]["details"]:
        if d[9][0] is not None:
            d[9][1] = [["list", "0", "0", 320, 100, "auto", "auto", [0, 0, 320, 160]]]
    frame["signals"].update(list=[0, 0, 320, 320, 100, 160, "listbox"], list_owner=[ui.PICKER+"menu", "DIV"],
                            messages=[[None, visible, "Loading..."]], message_nodes=[["P", True]], loading=[0])
    if visible:
        notice(frame, clips=[["list", "0", "0", 320, 100, "auto", "auto", [0, 0, 320, 160]]])
    else:
        frame["signals"]["hints"].append(None)
    list_page(frame)


def controlled_packet(d, *, compare_hits=True):
    """Independent synthetic comparison, constructed before there is a stream."""
    p = d["parameters"]
    packet = synthetic_packet(d)
    record = set(business.predicates_for(definition=d)["recordable"])
    if p["number"] in scenarios.BROWSE:
        record.remove("window/latest.applied")
    else:
        latest = None
        for point in p["states"]:
            if point == "release-"+str(len(p["order"])-1):
                latest = p["variants"][-1]
            for suffix in ("error", "diagnostic"):
                packet["checks"]["state/"+point+"."+suffix] = latest == suffix
            for suffix in ("choices", "available"):
                if suffix == "available" and not compare_hits:
                    continue
                name = "presentation/"+point+"."+suffix
                record.remove(name)
                packet["checks"][name] = "current" if latest == "ok" else "empty"
    return retain(packet, *record)


def controlled_reply(path, cat, data, **kwargs):
    """Test-owned upstream for the browse and all-success candidate programs."""
    u = urlsplit(path)
    query = parse_qs(u.query)
    if u.path == a.OPTIONS:
        page = int(query["page"][0])
        ranks = range(20*(page-1)+1, 20*page+1)
        if "q" in query:
            ranks = [101 if query["q"] == [cat.label(101)] else 999]
        items = [dict(external_id=cat.dept(i), name=cat.label(i), display_path=cat.path(i)) for i in ranks]
        return dict(code=200, data=dict(items=items, page=page, page_size=20, total=1 if "q" in query else 1000))
    if u.path == a.CANDIDATES:
        people = [(1, "a"), (2, "peer")] if query["department_external_id"] == [cat.dept(3)] else [(3, "b")]
        return dict(code=200, data=dict(items=[dict(directory_member_external_id="member-"+cat.key+name,
                    display_name="Person "+cat.key+name, representative=i != 2, user_id=i,
                    email=cat.account(name)+"@example.com") for i, name in people]))
    return fixture_reply(path, cat, data, **kwargs)


def departments(s, f, ranks):
    for rank in ranks:
        key = ui.PICKER+"option-"+s.cat.dept(rank)
        text = s.cat.path(rank)+" "+s.cat.dept(rank)
        f["signals"]["options"].append([key, True, text])
        top = 20 + 32*len(f["options"])
        f["options"].append(text)
        f["boxes"].append([key, False, 10, top, 200, 32])
        f["surfaces"].append([key, "visible", True, "false"])
        listing = f["signals"]["list"]
        clips = [["list", "0", "0", listing[2], listing[4], "auto", "auto",
                  listing[:2]+listing[3:6:2]]] if listing else []
        f["signals"]["details"].append([key, "option", None, None, None, 200, 200, 32, 32,
                                          geometry(f["boxes"][-1], len(f["signals"]["options"])-1, clips=clips)])
    if f["signals"]["list"]:
        list_page(f)


def member(s, f, generation, person, *, hidden=False):
    suffix = ("a", "peer", "b")[person-1]
    key = ui.APPROVER+"option-"+str(person)
    text = s.cat.marker(s.n, generation)+" Person "+s.cat.key+suffix+" · "+s.cat.account(suffix)+"@example.com"
    if person != 2:
        text += " · Representative"
    f["signals"]["panel"]["rows"].append(True)
    f["signals"]["members"].append([key, not hidden, text, None if hidden else len(f["boxes"])])
    f["fullChoices"].append(text)
    f["selected"] = " ".join(f["fullChoices"])
    if not hidden:
        f["choices"].append(text)
        f["boxes"].append([key, False, 10, 60+person*40, 160, 32])
        f["surfaces"].append([key, "visible", True, "false"])
        f["signals"]["details"].append([key, "option", None, None, None, 160, 160, 32, 32, geometry(f["boxes"][-1])])


def controlled_frames(s, *, waiting=True):
    """Supply complete, independent synthetic frames in the recorded delivery order."""
    frames = {}
    latest = len(s.p["order"])
    received = False
    for event in s.rows:
        if event["event"] not in ("view", "state"):
            continue
        f = event["state"]
        point = event.get("point") or "view:"+event["name"]
        frames[point] = f
        received |= point == "release-"+str(latest-1)
        if s.n in scenarios.BROWSE:
            if point == "view:open":
                departments(s, f, range(1, 21))
            elif received:
                departments(s, f, [999])
            elif waiting and s.p["order"][0] == 0 and point in ("issued", "release-0"):
                loading_frame(f)
        elif point in s.p["states"] or point in ("settled", "view:deliver"):
            key = ui.APPROVER+"select"
            f["label"] = s.cat.path(4 if latest == 2 else 3)
            f["signals"]["approver"] = [True, received]
            f["signals"]["panel"] = panel(received, 0)
            f["selected"] = ""
            f["boxes"].append([key, not received, 10, 20, 160, 32])
            f["surfaces"].append([key, "visible", True, None])
            f["signals"]["details"].append([key, "combobox", None, None, None, 160, 160, 32, 32, geometry(f["boxes"][-1])])
            if received:
                for person in ([3] if latest == 2 else [1, 2]):
                    member(s, f, latest, person)
    s.reanchor()
    return frames


def controlled_stream(n, *, waiting=True):
    with patch("test_delivery_isolated_observations.fixture_reply", controlled_reply):
        s = Stream(n)
    return s, controlled_frames(s, waiting=waiting)


def member_text(s, frame, whole, rows):
    """Append dormant namesakes. None has no box, [] has a box with no clipping ancestors."""
    prefix = frame["selected"]
    d = frame["signals"]
    for word, clips in rows:
        member(s, frame, 1, 3, hidden=clips is None)
        row = d["members"][-1]
        row[1] = False
        row[2] = frame["fullChoices"][-1] = word
        if clips is not None:
            box = frame["boxes"][-1]
            box[3] = 60 + 40*row[3]
            frame["choices"][-1] = word
            frame["surfaces"][-1][1:3] = ["hidden", False]
            d["details"][-1][9] = geometry(box, clips=clips, probes=[False]*4)
    frame["selected"] = (prefix+" "+whole).strip()


def focus_chain(frame, names, *, own=None, apart=False, alias=None):
    """A row, zero or more menu descendants and a combobox in one synchronous read."""
    d = frame["signals"]
    key, _, label, slot = d["members"][0]
    row = frame["boxes"][slot]
    messages = []
    for j, name in enumerate((*names, own)):
        chooser = j == len(names)
        word = "" if chooser else label[-(2+3*(len(names)-j)):]
        node = hint_node(frame, "notice-"+str(j) if name is None else name, word,
                         role="combobox" if chooser else None)
        node[0] = name
        box = frame["boxes"][node[3]]
        box[2:] = row[2:]
        if apart and not chooser:
            box[2] += 10
            box[4] = 20
        d["details"][node[3]][5:] = [box[4], box[4], box[5], box[5], geometry(box)]
        messages.append((node, "INPUT" if chooser else "SPAN", False))
    d["details"][-1][4] = d["panel"]["expanded"]
    hint_queries(frame, messages=messages)
    if alias is not None:
        d["members"].insert(alias, [key, False, "", None])
        d["panel"]["rows"].insert(alias, True)
        frame["fullChoices"].insert(alias, "")
    d["panel"]["focus"] = "input"
    frame.update(focused=key, focused_tag="INPUT", focused_next=False)


def list_read(frame, case):
    """Two selectors sharing a tree. Project its identity first, then vary exactly one reading."""
    d = frame["signals"]
    d.update(list=[0, 0, 60, 60, 15, 15, "listbox"], list_owner=[ui.PICKER+"menu", "DIV"])
    menu = [("menu", None)]
    if case.startswith("popup-"):
        item = [ui.APPROVER+"option-extra", False, "", None]
        d["members"].insert(1, item)
        frame["fullChoices"].insert(1, "")
        d["panel"]["rows"].insert(1, True)
        wrapper = ([ui.APPROVER+"select", True, frame["selected"], 0], "DIV", False)
        direct = case == "popup-inner"
        messages = ([] if direct else [wrapper]) + [(item, "SPAN", direct)]
        hint_queries(frame, messages=messages)
        if direct:
            tree = [(0, None), ("popup", 0), (1, "popup"), ("menu", "popup"), ("list", "menu"),
                    ("m1", "list"), (2, "popup")]
        else:
            tree = menu + [("list", "menu"), (0, "menu"), ("popup", 0),
                           (1, "popup"), ("m1", "popup"), (2, "popup")]
        list_tree(frame, tree, aliases={len(messages)-1: "m1"})
        if case == "popup-direct":
            d["message_nodes"][-1][1] = True
        return

    wide = case in ("list-wide", "list-tag", "list-width")
    separate = case in ("list-region", "list-earlier", "list-indirect", "list-only")
    row = hint_node(frame, "caption", "", role="region" if case == "list-region" else "listbox")
    slot = row[3]
    box, detail = frame["boxes"][slot], d["details"][slot]
    box[3] = 220
    if wide:
        box[4:] = [160, 32]
        detail[5:9] = d["list"][2:6] = [160, 160, 32, 32]
    detail[9] = geometry(box)
    messages = [(row, "DIV", False)]
    if case != "list-only":
        messages.append((["subnote", False, "", None], "SPAN", case != "list-indirect"))
    if case == "list-earlier":
        messages.reverse()
    hint_queries(frame, messages=messages)
    other = [(0, None), ("popup", 0), (1, "popup"), (2, "popup")]
    if separate:
        nested = [("list", "menu")]
        if case == "list-earlier":
            nested.append(("h0", "list"))
        nested.append((slot, "menu"))
        if case == "list-region":
            nested = [(slot, "menu"), ("list", "menu"), ("h1", "list")]
        if case == "list-indirect":
            nested.append(("h1", "menu"))
        list_tree(frame, other + menu + nested)
    else:
        d["list_owner"][0] = row[0]
        list_tree(frame, other + menu + [(slot, "menu"), ("h1", slot)], first=slot, owner=slot)
        if case == "list-owner":
            d["list_owner"][0] = ui.PICKER+"menu"
        if case == "list-tag":
            d["message_nodes"][0][0] = "SECTION"
        if case == "list-width":
            d["list"][2] -= 1


def scroll_read(frame, case):
    """Project the menu, selector and any common scroll ancestor in one read."""
    d = frame["signals"]
    d.update(list=[0, 0, 160, 160, 100, 100, "listbox"], list_owner=[ui.PICKER+"menu", "DIV"])
    if case.startswith("diagnostic-"):
        note = ["quota-reset-unmatched-representatives", False, "", None]
        first = ["other", False, "", None] if case == "diagnostic-other" else note
        nested = case in ("diagnostic-alert", "diagnostic-swap")
        hint_queries(frame, messages=[(first, "SPAN", False), (note, "SPAN", False)],
                     alerts=[first] if nested else [], diagnostic=note)
        aliases = {2: "h0"}
        aliases[2+int(nested)] = "h1" if case in ("diagnostic-late", "diagnostic-swap", "diagnostic-other") else "h0"
        list_tree(frame, [("menu", None), ("h0", "menu"), ("h1", "menu"), ("list", "menu"),
                          (0, None), ("popup", 0), (1, "popup"), (2, "popup")],
                  aliases=aliases, gaps=("h1",) if nested else ())
        return

    shared = case.startswith("shared-")
    wrapper = [ui.APPROVER+"select", True, frame["selected"], 0]
    popup = hint_node(frame, "caption", frame["selected"], role="listbox")
    h = 102 if case == "wheel-taller" else 100
    box, detail = frame["boxes"][3], d["details"][3]
    box[2:] = [10, 90, 160, h]
    detail[5:] = [160, 160, h, h, geometry(box)]
    hint_queries(frame, messages=[(wrapper, "DIV", False), (popup, "DIV", False)])
    tree = [("menu", None)]
    if shared:
        d["list_owner"] = ["caption", "DIV"]
    else:
        tree.append(("list", "menu"))
    tree.extend([(0, "menu"), (3, 0), (1, 3), (2, 3)])
    list_tree(frame, tree, first=3 if shared else "list", owner=3 if shared else "menu",
              popup=3, gaps=(1, 2) if case == "scroll-inner" else ())
    mode = "hidden" if case.endswith("-hidden") else "auto"
    parent = mode == "auto" and not case.endswith("-missing") and case != "scroll-inner"
    kind = "list" if shared else "panel" if parent else "clip"
    clip = [kind, "10", "90", 160, h, "hidden", mode, None if kind == "clip" else [0, 0, 160, h]]
    for index in (1, 2):
        d["details"][index][9][1] = [deepcopy(clip)]
    if parent:
        d["panel"].update(port=clip, wheel=[90, 90+h//2])
    if case == "wheel-offset":
        d["panel"]["wheel"][1] += 1
    if case in ("wheel-absent", "wheel-covered"):
        d["panel"]["wheel"] = None
    if case == "wheel-covered":
        frame["surfaces"][3][2] = False


def menu_owner(frame, key, *, notice=None, owner="mid", other=()):
    """The nearest named ancestor is a boxless role=option or a referenced notice."""
    d = frame["signals"]
    d.update(list=[0, 0, 160, 160, 100, 100, "listbox"], list_owner=[key, "DIV"])
    parents = [("menu", None)]
    if notice:
        hint_queries(frame, messages=[([notice, False, "", None], "SPAN", False)])
        parents.append(("h0", "menu"))
    if owner != "h0":
        parents.append((owner, "menu"))
    list_tree(frame, parents + [("list", owner), *other, (0, None), ("popup", 0),
                                (1, "popup"), (2, "popup")], owner=owner)


def empty_popup(frame, *, listed=False, height=100, hit=True, wheel=True, child=False,
                scroll=True, outer="auto", boxed=True):
    """A selector with no members. The optional plain child is outside every box query."""
    d = frame["signals"]
    wrapper = frame["boxes"][0][0]
    h = 110 if listed else 32
    d.update(list=[0, 0, 160, 160, h, h, "listbox"],
             list_owner=[wrapper if listed else ui.PICKER+"menu", "DIV"])
    messages = [([wrapper, True, "", 0], "DIV", False)]
    popup = 1 if boxed else "popup"
    above = not scroll and outer in ("auto", "scroll", "overlay")
    clip = ["list" if listed else "panel" if above else "clip", "10", "90", 160, 110,
            outer, outer, [0, 0, 160, 110] if listed or above else None]
    if boxed:
        messages.append((hint_node(frame, "caption", "", role="listbox"), "DIV", listed))
        box = frame["boxes"][1]
        box[2:] = [10, 90, 160, height]
        frame["surfaces"][1][2] = hit
        d["details"][1][5:] = [160, 160, height, height, geometry(box, clips=[deepcopy(clip)])]
    hint_queries(frame, messages=messages)
    if listed:
        list_tree(frame, [("menu", None), (0, "menu"), ("list", 0), (popup, "list")], owner=0, popup=popup)
    else:
        list_tree(frame, [("menu", None), ("list", "menu"), (0, "menu"), (popup, 0)], popup=popup, gaps=(popup,))
    panel = d["panel"]
    if scroll or above:
        if scroll or not boxed:
            panel["fallback"] = "child" if child else "popup"
        if above:
            panel["port"] = clip
        elif child:
            panel["port"] = ["panel", "10", "90", 160, height, "auto", "auto", [0, 0, 160, height]]
        if wheel:
            panel["wheel"] = [90, 145 if above else 90+height//2]
    return panel


def outer_source(frame, *, height=110, leaf=False, gap=False, cached=False, anonymous=False):
    """An outer box, a possible skipped layer, then a popup with or without a hint."""
    d = frame["signals"]
    d.update(list=[0, 0, 160, 160, 32, 32, "listbox"], list_owner=[ui.PICKER+"menu", "DIV"])
    messages = [[frame["boxes"][0][0], True, "", 0], hint_node(frame, "middle", "")]
    box = frame["boxes"][1]
    box[2:] = [10, 90, 160, height]
    d["details"][1][5:] = [160, 160, height, height, geometry(box)]
    parents = [("menu", None), ("list", "menu"), (0, "menu"), (1, 0)]
    if leaf:
        # Two unboxed namesakes are two occurrences, neither can be shown.
        messages.append(["caption", False, "", None])
        parents.append(("h2", 1))
    parents.append(("popup", parents[-1][0]))
    aliases = {}
    if not anonymous:
        aliases[len(messages)] = "popup"
        messages.append(["caption", False, "", None])
    h = 108 if gap or anonymous else height
    port = ["panel", "10", "90", 160, h, "auto", "auto", [0, 0, 160, h]]
    if cached:
        assert not leaf
        messages.append(hint_node(frame, "item", ""))
        parents.append((2, "popup"))
        frame["boxes"][2][2:] = [100, 95, 30, 12]
        d["details"][2][5:] = [30, 30, 12, 12, geometry(frame["boxes"][2], clips=[deepcopy(port)])]
    hint_queries(frame, messages=[(r, "DIV", False) for r in messages])
    list_tree(frame, parents, aliases=aliases, gaps=("popup",) if gap else ())
    d["panel"].update(port=port, fallback=None if cached else "popup" if leaf else "child",
                      wheel=[90, 90+h//2])
    return d["panel"]


def member_source(frame, *, inner=(), outer=(), visible=False):
    """The popup itself is a member. Only its proper descendants see the port."""
    d = frame["signals"]
    port = ["panel", "10", "90", 160, 100, "auto", "auto", [0, 0, 160, 100]]
    for key, role, h, clips in (("a", "listbox", 100, outer), ("b", "option", 32, [*inner, port, *outer])):
        row = hint_node(frame, ui.APPROVER+"option-"+key, "", role=role)
        row[1] = visible
        d["members"].append(row)
        index = row[3]
        box = frame["boxes"][index]
        box[2:] = [10, 90, 160, h]
        frame["surfaces"][index][1:3] = ["visible" if visible else "hidden", visible]
        geom = geometry(box, clips=deepcopy(list(clips)), probes=[visible]*4)
        d["details"][index][5:] = [160, 160, h, h, geom]
    frame.update(choices=["", ""], fullChoices=["", ""])
    d["panel"].update(port=port, rows=[True, True], wheel=[90, 140] if visible else None)
    return d["details"][2][9][1]


def wheel_notice(frame, query, *, wheel=(90, 140), text="", words=(), inner=False, leaf=False, top=124, height=32):
    """One measured notice and an independently queried popup, without a department list."""
    d = frame["signals"]
    port = ["panel", "10", "90", 160, 100, "auto", "auto", [0, 0, 160, 100]]
    name = {"menu": "caption", "diagnostic": ui.DIAGNOSTIC, "alert": "status-line"}[query]
    row = hint_node(frame, name, text, role="alert" if query == "alert" else None)
    box = frame["boxes"][row[3]]
    box[2:] = [10, top, 160, height]
    geom = geometry(box, clips=[deepcopy(port)] if inner else [])
    d["details"][row[3]][5:] = [160, 160, height, height, geom]
    hint_queries(frame, messages=[(row, "DIV", False)] if query == "menu" else [],
                 diagnostic=row if query == "diagnostic" else None, alerts=[row] if query == "alert" else [])
    d["members"] = [[ui.APPROVER+"option-"+str(i), False, word, None] for i, word in enumerate(words)]
    frame.update(fullChoices=list(words), selected="".join(words))
    d["panel"].update(port=None if leaf else port, rows=[True]*len(words), wheel=list(wheel) if wheel else None,
                      fallback="popup" if leaf else None if inner else "child")
    return row


def member_alerts(frame, order, owner, warnings, *, leaf=True, following=None):
    """Project unboxed rows in document order, with an independent global alert query."""
    def row(key):
        return [ui.APPROVER+"option-"+key, False, "B", None]

    d = frame["signals"]
    d["members"] = [row(key) for key in order]
    frame.update(fullChoices=["B"]*len(order), selected="" if owner is None else "B")
    port = ["panel", "10", "90", 160, 100, "auto", "auto", [0, 0, 160, 100]]
    d["panel"].update(port=port, wheel=[90, 140], fallback="popup" if leaf else "child",
                      rows=[i == owner for i in range(len(order))])
    hint_queries(frame, alerts=[row(key) for key in warnings], following=row(following) if following else None)


def popup_focus(frame, *, menu=None, twin=None, child=False, chooser=False, tag="DIV",
                popup_tag="DIV", wrapper=False, active=False):
    """A named listbox in the selector. Optionally place a namesake beside its subtree."""
    owner = int(twin == "before")
    member_alerts(frame, "aa" if twin else "a", owner, "", leaf=not child)
    d = frame["signals"]
    row = d["members"][owner]
    if twin:
        d["members"][1-owner][2] = frame["fullChoices"][1-owner] = ""
    frame.update(focused=frame["boxes"][0][0] if wrapper else row[0],
                 focused_tag="INPUT" if chooser else tag, focused_next=False)
    d["panel"]["focus"] = "input" if chooser else "inside"
    d["list_focus"] = active
    if not menu:
        return
    popup = "m"+str(owner)
    nodes = [(0, None)]
    if twin == "before":
        nodes.append(("m0", 0))
    nodes.append(("menu", 0))
    if menu == "later":
        nodes.append(("list", "menu"))
    nodes.append((popup, "menu"))
    if twin in ("after", "outside"):
        nodes.append(("m1", 0 if twin == "after" else None))
    first = menu == "first"
    d.update(list=[0, 0, 0, 0, 0, 0, "listbox"],
             list_owner=[row[0], popup_tag] if first else [ui.PICKER+"menu", "DIV"])
    hint_queries(frame, messages=[(row, popup_tag, False)])
    list_tree(frame, nodes, first=popup if first else "list", owner=popup if first else "menu",
              popup=popup, gaps=("menu",), aliases={0: popup}, other_lists=(popup,))


def counted_focus(frame, key, *, menu=True):
    """The outside focus needs its own occurrence of this name."""
    member_alerts(frame, "", None, "")
    frame.update(selected="B", focused=key, focused_tag="DIV", focused_next=False)
    d = frame["signals"]
    panel = d["panel"]
    panel["focus"] = "other"
    row = [key, False, "B", None]
    if menu:
        d.update(list=[0, 0, 0, 0, 0, 0, "listbox"], list_owner=[key, "DIV"])
        hint_queries(frame, messages=[(row, "DIV", False)])
        list_tree(frame, [(0, None), ("menu", 0), ("popup", "menu")], first="popup", owner="popup",
                  gaps=("menu",), aliases={0: "popup"})
    else:
        # The two alert boxes prove that the intervening unboxed
        # alert also lies inside, even without a list reference.
        panel.update(fallback=None, wheel=[80, 110])
        panel["port"][1:3] = ["0", "60"]
        left, right = [hint_node(frame, name, "", role="alert", clips=[panel["port"]])
                       for name in ("left", "right")]
        hint_queries(frame, alerts=[left, row, right])


def sibling_focus(frame, *, key=ui.WRAPPER, inside=False):
    """Only the first selector has a box. The sibling contains a focusable DIV."""
    d = frame["signals"]
    frame.update(focused=ui.WRAPPER if inside else key, focused_tag="DIV")
    d["panel"].update(id=None, owned=False, expanded=None, filter=None, selection=None,
                      focus="inside" if inside else "other",
                      copies=[[False, not inside, None, 0]] if key == ui.WRAPPER else [])
    hint_queries(frame, following=[key, False, "", None])


def counted_notices(frame, key, *, listed=False, partial=False, words=("X", "Y")):
    """Two menu positions. Either both warn or just the last, followed by an outside alert."""
    sibling_focus(frame, key=key, inside=True)
    frame[ui.COUNTED[key]] = 3 if partial else 2
    rows = [[key, False, word, None] for word in words]
    hint_queries(frame, messages=[(row, "DIV", False) for row in rows], alerts=rows[::-1] if partial else rows)
    parents = [(0, None), ("menu", None)]
    if listed:
        frame["signals"].update(list=[0, 0, 0, 0, 0, 0, "listbox"], list_owner=[ui.PICKER+"menu", "DIV"])
        parents.append(("list", "menu"))
    parents.extend([("h0", "menu"), ("h1", "menu")])
    if partial:
        parents.append(("h3", None))
    list_tree(frame, parents, first="list" if listed else None, owner="menu" if listed else None,
              aliases={2: "h1"} if partial else {2: "h0", 3: "h1"})


def counted_peer(frame, key, *, alert=False, inner=2, peer=None):
    """Selector copies bracket a menu interval. Its next sibling lies outside that interval."""
    sibling_focus(frame, key=key, inside=True)
    peer = peer or key
    frame[ui.COUNTED[key]] = inner + int(peer == key)
    last = inner + 1
    frame["signals"]["panel"]["copies"] = [[True, False, None, i] for i in (0, last)]
    messages = [([k, False, "", None], "DIV", False) for k in [ui.WRAPPER, *([key]*inner), ui.WRAPPER]]
    row = [peer, False, "", None]
    hint_queries(frame, messages=messages, alerts=[row] if alert else (),
                 adjacent=0 if alert else None, following=None if alert else row)
    if peer == key:
        names = ["h"+str(i) for i in range(last+1)]
        parents = [(0, None), ("menu", 0), *((n, "menu") for n in names), ("h"+str(last+1), None)]
        list_tree(frame, parents, first=None, owner=None, copies=(names[0], names[-1]))


def menu_focus(frame, key=None, *, chooser=False):
    """The leaf and the active branch are siblings inside a menu under the first selector."""
    popup_focus(frame, menu="first", chooser=chooser)
    d = frame["signals"]
    frame["focused"] = key or ui.PICKER+"menu"
    if key is None:
        return
    popup = d["members"][0]
    row = [key, False, "", None]
    hint_queries(frame, messages=[(popup, "DIV", False), (row, "DIV", False)])
    if key == popup[0]:
        frame["fullChoices"].append("")
        d["members"].append(row)
        d["panel"]["rows"].append(False)
    copies = key == ui.WRAPPER
    if copies:
        d["panel"]["copies"] = [[True, True, None, 1]]
    branch = "m1" if key == popup[0] else "branch"
    list_tree(frame, [(0, None), ("menu", 0), ("m0", "menu"), (branch, "menu")],
              first="m0", owner="m0", popup="m0", gaps=("menu",), aliases={0: "m0", 1: branch},
              copies=["branch"] if copies else [], other_lists=("m0",))


def anonymous_popup(frame, *, shared=False, gap=False, extra=0, inset=0):
    """The popup has a border box, but matches neither the box nor hint selector."""
    d = frame["signals"]
    owner = frame["boxes"][0][0] if shared else ui.PICKER+"menu"
    width = 160-inset
    d.update(list=[0, 0, width, width, 100, 100, "listbox"], list_owner=[owner, "DIV"])
    hint_queries(frame, messages=[([frame["boxes"][0][0], True, frame["selected"], 0], "DIV", False)])
    parents = [("menu", None)]
    if not shared:
        parents.append(("list", "menu"))
    parents.append((0, "menu"))
    # Only the path to closest() records intervening anonymous elements.
    parent = 0
    if gap and shared:
        parents.append(("layer", 0))
        parent = "layer"
    list_tree(frame, parents + [("popup", parent), (1, "popup"), (2, "popup")],
              first="popup" if shared else "list", owner=0 if shared else "menu",
              gaps=("popup",) if gap and not shared else ())
    port = ["list" if shared else "panel", str(10+inset), "90", width, 100, "hidden", "auto",
            [0, 0, width, 100]]
    d["panel"].update(port=port, wheel=[90, 140])
    for i in (1, 2):
        box, detail = frame["boxes"][i], d["details"][i]
        box[2], box[4] = 10+inset, width
        detail[5:7] = [width, width]
        clips = [deepcopy(port)] + [["clip", "10", "90", 160, 100, "hidden", "hidden", None]
                                    for _ in range(extra)]
        detail[9] = geometry(box, clips=clips)


def shared_read(s, frame, case):
    """Vary only the synchronous DOM evidence, before projecting the stream."""
    signals = frame["signals"]
    details = signals["details"]
    if case in ("owner-spare", "owner-missing"):
        return menu_owner(frame, "outer" if case == "owner-spare" else signals["members"][0][0])
    if case in ("port-gap", "port-direct", "port-shared", "port-border"):
        return anonymous_popup(frame, gap=case == "port-gap", shared=case == "port-shared",
                               inset=81 if case == "port-border" else 0, extra=int(case != "port-border"))
    if case.startswith(("diagnostic-", "shared-", "split-", "wheel-", "scroll-")):
        return scroll_read(frame, case)
    if case.startswith(("list-", "popup-")):
        return list_read(frame, case)
    if case in ("menu-missing", "menu-listed", "menu-option", "menu-unboxed",
                "menu-late", "menu-nearer", "menu-backward"):
        focus_chain(frame, (), alias={"menu-unboxed": 1, "menu-late": 2}.get(case))
        row = signals["members"][0]
        if case != "menu-option":
            details[row[3]][1] = None
        if case in ("menu-listed", "menu-backward"):
            slot = signals["hints"][0]
            at = int(case == "menu-backward")
            for seq in (frame["boxes"], frame["surfaces"], details):
                seq[slot][0] = "notice-"+str(1-at)
            signals["messages"].insert(at, row[:3])
            signals["message_nodes"].insert(at, ["LI", False])
            signals["hints"].insert(at, row[3])
        if case == "menu-nearer":
            # An unmeasured role=option can carry this id below the menu.
            frame["focused"] = "field"
        return
    if case in ("paging-parent", "paging-apart", "paging-hint", "literal-next"):
        focus_chain(frame, ())
        row = signals["members"][0]
        box = ["next", False, *frame["boxes"][row[3]][2:]]
        if case == "paging-apart":
            box[3] = 50
        frame.update(pager="page", disabled=False)
        slot = signals["hints"][0] if case == "literal-next" else row[3]
        frame["boxes"].insert(slot, box)
        frame["surfaces"].insert(slot, ["next", "visible", True, None])
        details.insert(slot, ["next", None, None, None, None, 160, 160, 32, 32, geometry(box)])
        for member_row in signals["members"]:
            member_row[3] += int(member_row[3] >= slot)
        signals["hints"][0] += 1
        if case in ("paging-hint", "literal-next"):
            for seq in (frame["boxes"], frame["surfaces"], details):
                seq[signals["hints"][0]][0] = "notice-1"
            signals["messages"].insert(0, ["next", True, row[2]])
            signals["message_nodes"].insert(0, ["SPAN", False])
            signals["hints"].insert(0, slot)
        return
    if case in ("nearer", "farther", "apart", "intervening", "too-late"):
        focus_chain(frame, ("caption",), apart=case == "apart", alias={"intervening": 1, "too-late": 2}.get(case))
        if case == "nearer":
            frame["focused"] = "caption"
        return
    if case in ("combobox", "outer-expanded", "other-element", "inner-expanded", "focus-self", "focus-outer"):
        child = hint_node(frame, ui.APPROVER+"field", "", role="combobox")
        for seq in (frame["boxes"], frame["surfaces"], details):
            seq.insert(1, seq.pop())
        child[3] = 1
        for row in signals["members"]:
            row[3] += 1
        hint_queries(frame, messages=[(child, "DIV" if case == "other-element" else "INPUT", False)])
        details[1][4] = "false" if case in ("inner-expanded", "other-element") else "true"
        details[0][4] = "false" if case == "outer-expanded" else "true"
        if case in ("focus-self", "focus-outer"):
            signals["panel"]["focus"] = "input"
            frame.update(focused=child[0] if case == "focus-self" else frame["boxes"][0][0],
                         focused_tag="INPUT", focused_next=False)
        return
    if case in ("title", "empty-title", "inner-title", "own-title", "prior-title"):
        if case == "inner-title":
            details[1][3] = "nested"
        else:
            details[1][2:4] = ["" if case == "empty-title" else "label"]*2
        if case == "own-title":
            details[0][2:4] = ["", ""]
        if case == "prior-title":
            details[0][3] = "earlier title on an unmeasured node"
        return
    if case in ("menu", "listed", "option", "unboxed", "disjoint", "unbound-menu"):
        member_text(s, frame, "uvwxvw" if case == "disjoint" else "uvwx",
                    [("uvwx", []), ("vw", None if case == "unboxed" else [])])
        outer, inner = signals["members"][-2:]
        details[outer[3]][1] = "status"
        if inner[3] is not None and case != "option":
            details[inner[3]][1] = None
        messages = [(outer, "DIV", False)]
        if case == "listed":
            messages.append((inner, "SPAN", False))
        hint_queries(frame, messages=messages)
        if case == "unbound-menu":
            signals["panel"]["rows"][-1] = False
        return
    if case in ("joint", "joint-listed", "joint-title", "joint-later"):
        # The second name must share either the first name's characters
        # (menu query) or the last name's characters (title query).
        member_text(s, frame, "uvwuvwvw" if case == "joint-later" else "uvwuvw",
                    [("uvw", []), ("uvw", []), ("vw", [])])
        first, second, last = signals["members"][-3:]
        details[0][2:4] = ["frame"]*2
        details[first[3]][1] = "status"
        details[second[3]][1] = None
        details[last[3]][2:4] = ["inner"]*2
        if case == "joint-title":
            details[second[3]][3] = "inner"
        messages = [(first, "DIV", False)]
        if case == "joint-listed":
            messages.append((second, "SPAN", False))
        hint_queries(frame, messages=messages)
        return
    if case in ("centres", "fragments", "safe-option", "same-miss"):
        slot = 1 if case == "safe-option" else 2
        box = frame["boxes"][slot]
        box[2:] = frame["boxes"][slot-1][2:]
        if case == "fragments":
            # The second centre misses. Its first quadrant is the other centre.
            box[2:] = [80, 108, 40, 32]
        if case == "safe-option":
            signals["panel"]["point"] = [90, 36]
        if case in ("fragments", "same-miss"):
            frame["surfaces"][slot][2] = False
        signals["details"][slot][9] = geometry(box, probes=[False]*4 if case == "same-miss" else None)
        return
    if case in ("gap", "suffix", "repeat", "boxless", "outside-gap"):
        clip = ["clip", "0", "0", 320, 500, "hidden", "hidden", None]
        inner = ["clip", "0", "0", 310, 400, "clip", "clip", None]
        middle = {"suffix": [inner, clip], "boxless": None}.get(case, [])
        member_text(s, frame, "abcdefcde" if case == "repeat" else "abcdef",
                    [("abcdef", [clip]), ("", middle), ("cde", None)])
        if case == "outside-gap":
            signals["panel"]["rows"][-1] = False
        return
    prefix = frame["selected"]
    first, second, whole = {"cross": ("abcd", "cdef", "abcdef"),
                            "nested": ("abcdef", "cde", "abcdef"),
                            "later": ("abcd", "cdef", "abcdefcdef")}[case]
    for text in (first, second):
        member(s, frame, 1, 3, hidden=True)
        signals["members"][-1][2] = frame["fullChoices"][-1] = text
    frame["selected"] = prefix+" "+whole


def failure_frames(s, *shown):
    frames = controlled_frames(s)
    for point in (*s.p["states"], "settled", "view:deliver"):
        f = frames[point]
        f["boxes"][0][1] = True
        for items in (f["boxes"], f["surfaces"], f["signals"]["details"]):
            del items[1:]
        f.update(choices=[], fullChoices=[], selected="")
        f["signals"].update(approver=[True, False], panel=panel(False, 0), members=[])
        if point in shown:
            text = "Failed to load approvers. Select the department again."
            f["signals"].update(alerts=[[None, True, text]], candidate_alert=0)
            f["errors"].append(text)
            notice(f, role="alert")
    s.reanchor()
    return frames


class InspectedStream(Stream):
    """One native opening and two non-overlapping visible slices at the same release."""

    def state(self, label):
        super().state(label)
        if not label.startswith("release-"):
            return
        i = int(label[8:])
        order = self.p["order"]
        if 2 not in order[:order.index(i)+1]:
            return
        anchor = len(self.rows)
        picker = ui.APPROVER+"select"
        for action, amount in (("open", 0), ("advance", 40), ("back", -40), ("close", 0)):
            if action == "open":
                self.dom(picker, "pointerdown", tag="DIV").update(x=90, y=36)
                self.dom(picker, "focusin", tag="INPUT")
                self.dom(picker, tag="DIV")
            elif action == "close":
                self.dom(picker, "keydown", "Escape", tag="INPUT")
            else:
                self.dom(picker, "wheel", tag="DIV").update(x=100, y=120, delta=amount, mode=0)
            self.read_inputs()
            self.emit("panel", origin=anchor, index=i, operation=action, amount=amount, state=self.snapshot())


def inspected_frames(s):
    frames = controlled_frames(s)
    for segment in (r for r in s.rows if r["event"] == "panel"):
        key = "release-"+str(segment["index"])
        anchor = frames[key]
        op = segment["operation"]
        if op == "open":
            full = deepcopy(anchor)
            for lines in (anchor["boxes"], anchor["surfaces"], anchor["signals"]["details"]):
                del lines[1:]
            anchor["choices"], anchor["fullChoices"], anchor["signals"]["members"] = [], [], []
            anchor["selected"] = ""
            anchor["signals"]["panel"] = dict(panel(False, 0), point=[90, 36])
        state = segment["state"] = deepcopy(anchor if op == "close" else full)
        control = state["signals"]["panel"]
        control["focus"] = "input"
        state.update(focused=ui.APPROVER+"select", focused_tag="INPUT")
        if op == "close":
            continue
        offset = int(op == "advance")*40
        port = ["panel", "0", "100", 200, 40, "hidden", "auto", [0, offset, 200, 80]]
        control.update(port=port, wheel=[100, 120])
        for i in (1, 2):
            box = state["boxes"][i]
            box[3] = 100+(i-1)*40-offset
            hit = box[3] == 100
            state["surfaces"][i][2] = hit
            state["signals"]["details"][i][9] = geometry(box, clips=[deepcopy(port)], probes=None if hit else [])
    s.reanchor()
    return frames


def inspection_stream(n):
    with patch("test_delivery_isolated_observations.fixture_reply", controlled_reply):
        s = InspectedStream(n)
    return s, inspected_frames(s)


def browse_packet(d, route):
    if route == "window":
        return controlled_packet(d)
    packet = synthetic_packet(d)
    record = set(business.predicates_for(definition=d)["recordable"])
    order = d["parameters"]["order"]
    for pos, i in enumerate(order):
        name = f"state/release-{i}.target"
        packet["checks"][name] = 1 in order[:pos+1]
        record.remove(name)
    return retain(packet, *record)


def move_target(f, issue):
    box = f["boxes"][0]
    if issue == "zero":
        box[4] = 0
    elif issue == "outside":
        box[3] = f["height"]+30
    elif issue == "move":
        box[3] += 4
    hit = issue in ("plain", "move")
    f["surfaces"][0][2] = hit
    f["signals"]["details"][0][9] = geometry(box, 0, probes=None if hit else (
        [False]*4 if issue == "obscured" else [False, True, False, False] if issue == "partial" else []))


class Business(unit.Offline):
    def assert_reading(self, frame, *, conflict=False):
        driver = SimpleNamespace(api=SimpleNamespace(check=lambda value: require(value, "stopped")))
        for check in (lambda: ui.Session.check_frame(driver, frame), lambda: observations.shape(frame, frame)):
            if conflict:
                with self.assertRaises(Blocked):
                    check()
            else:
                check()

    def test_first_listbox_is_one_occurrence_in_the_ordered_read(self):
        for case in ("list-region", "list-named", "list-earlier", "list-indirect", "list-only", "list-wide",
                     "list-owner", "list-tag", "list-width", "popup-earlier", "popup-inner", "popup-direct"):
            with self.subTest(case=case):
                s, frames = controlled_stream(48)
                f = frames["release-2"]
                list_read(f, case)
                s.reanchor()
                conflict = case in ("list-owner", "list-tag", "list-width", "popup-direct")
                self.assert_reading(f, conflict=conflict)
                if conflict:
                    for check in (s.check, lambda: read(s)):
                        with self.assertRaisesRegex(Blocked, "conflicting-directory-list"):
                            check()
                else:
                    self.assertEqual(s.check()["states"], 4)
                    self.assertFalse(read(s)["unproven"])
                if case == "list-region":
                    d = f["signals"]
                    d["details"][3][1] = "listbox"
                    self.assert_reading(f, conflict=True)
                    # Even a consistent role bit cannot put a later
                    # list first while keeping the same direct child.
                    refs, rows, matches = d["list_refs"]
                    rows[refs[5+3]-1][1] |= 2
                    self.assert_reading(f, conflict=True)
                    matches.insert(0, refs[5+3])
                    self.assert_reading(f, conflict=True)

    def test_list_namesakes_share_neither_an_identity_nor_dimensions(self):
        f = Stream(213).row("view")["state"]
        d = f["signals"]
        d.update(list=[0, 0, 60, 60, 15, 15, "listbox"], list_owner=["caption", "DIV"])
        clip = ["list", "3", "57", 60, 15, "visible", "visible", [0, 0, 60, 15]]
        a = hint_node(f, "caption", "first", role="listbox")
        b = hint_node(f, "caption", "first", clips=[clip])
        c = hint_node(f, "caption", "first", role="listbox")
        d["details"][2][5] -= 1
        hidden = ["caption", False, "first", None]
        hint_queries(f, messages=[(a, "DIV", False), (b, "SPAN", True), (c, "SECTION", False),
                                  (hidden, "SPAN", False)])
        list_tree(f, [("menu", None), (0, "menu"), (1, 0), (2, "menu"), ("h3", "menu")], first=0, owner=0)
        self.assert_reading(f)
        for change in ("first", "owner", "blind", "alias", "gap", "type", "self", "order", "orphan", "clip",
                       "skip", "duplicate", "reverse"):
            with self.subTest(change=change):
                other = deepcopy(f)
                signals = other["signals"]
                refs, rows, matches = signals["list_refs"]
                if change == "first":
                    refs[1:3] = [refs[7]]*2
                if change == "owner":
                    refs[2] = refs[7]
                if change == "blind":
                    signals["list_refs"] = None
                if change == "alias":
                    refs[-1] = refs[7]
                if change == "gap":
                    rows[refs[6]-1][0] *= -1
                if change == "type":
                    refs[0] = True
                if change == "self":
                    rows[-1][0] = len(rows)
                if change == "order":
                    refs[5], refs[7] = refs[7], refs[5]
                if change == "orphan":
                    rows.append([1, 0])
                if change == "clip":
                    signals["details"][1][9][1].clear()
                if change == "skip":
                    matches.pop(0)
                if change == "duplicate":
                    matches.append(matches[-1])
                if change == "reverse":
                    matches.reverse()
                self.assert_reading(other, conflict=True)

    def test_first_list_owner_path_includes_anonymous_ancestors_and_stops_at_the_first_name(self):
        f = Stream(213).row("view")["state"]
        d = f["signals"]
        d.update(list=[0, 0, 60, 60, 15, 15, "listbox"], list_owner=[ui.PICKER+"menu", "DIV"])
        note = [None, False, "", None]
        hint_queries(f, messages=[(note, "SPAN", False)])
        list_tree(f, [("menu", None), ("gap", "menu"), ("list", "gap"), ("h0", "list")], gaps=("h0",))
        self.assert_reading(f)
        for change in ("closer", "missing", "cycle", "earlier", "direct"):
            with self.subTest(change=change):
                other = deepcopy(f)
                _, rows, _ = other["signals"]["list_refs"]
                if change == "closer":
                    rows[1][1] = 1
                if change == "missing":
                    rows[2][0] = -2
                if change == "earlier":
                    rows[1][1] = 2
                if change == "cycle":
                    rows[1][0] = 3
                if change == "direct":
                    rows[3][0] = 3
                self.assert_reading(other, conflict=True)

    def test_equal_unboxed_notices_can_each_be_the_alert_but_cannot_swap_just_one_reference(self):
        f = Stream(213).row("view")["state"]
        d = f["signals"]
        d.update(list=[0, 0, 0, 0, 0, 0, "listbox"], list_owner=[ui.PICKER+"menu", "DIV"])
        note = ["note", False, "", None]
        hint_queries(f, messages=[(note, "SPAN", True)]*2, alerts=[note])
        for alert in ("h0", "h1"):
            list_tree(f, [("menu", None), ("list", "menu"), ("h0", "list"), ("h1", "list")],
                      aliases={2: alert})
            self.assert_reading(f)
            refs = d["list_refs"][0]
            refs[-1] = refs[-3] if alert == "h1" else refs[-2]
            self.assert_reading(f, conflict=True)

    def test_closest_name_belongs_to_the_complete_query_by_occurrence(self):
        for source in ("members", "option", "all"):
            with self.subTest(source=source):
                s, frames = controlled_stream(48)
                f = frames["release-2"]
                d = f["signals"]
                if source == "members":
                    key = d["members"][0][0]
                    other = []
                else:
                    key = ui.PICKER+("all" if source == "all" else "option-x")
                    d["options"].append([key, False, ""])
                    other = [("d0", None)]
                menu_owner(f, "outer", other=other)
                self.assert_reading(f)
                # The same id exists elsewhere, but not at this reference.
                d["list_owner"][0] = key
                self.assert_reading(f, conflict=True)
                s.reanchor()
                for check in (s.check, lambda: read(s)):
                    with self.assertRaisesRegex(Blocked, "conflicting-directory-list"):
                        check()

                # Include the actual ancestor at its original position.
                if source == "members":
                    d["members"].insert(0, [key, False, "", None])
                    d["panel"]["rows"].insert(0, False)
                    f["fullChoices"].insert(0, "")
                    menu_owner(f, key, owner="m0")
                else:
                    d["options"].insert(0, [key, False, ""])
                    menu_owner(f, key, owner="d0", other=[("d1", None)])
                self.assert_reading(f)
                s.reanchor()
                self.assertEqual(s.check()["states"], 4)
                if source == "members":
                    self.assertIn("presentation/release-2.choices", read(s)["unproven"])
                else:
                    self.assertFalse(read(s)["unproven"])

    def test_document_counts_share_only_the_same_reference(self):
        for field, key in (("entry", "quota-reset-department-select"), ("section", ui.SECTION)):
            for owner, name in (("h0", key), ("mid", "outer"), ("mid", key)):
                with self.subTest(field=field, owner=owner, name=name):
                    s, frames = controlled_stream(48)
                    f = frames["release-2"]
                    menu_owner(f, name, notice=key, owner=owner)
                    self.assertEqual(f[field], 1)
                    conflict = owner != "h0" and name == key
                    self.assert_reading(f, conflict=conflict)
                    if conflict:
                        s.reanchor()
                        for check in (s.check, lambda: read(s)):
                            with self.assertRaisesRegex(Blocked, "wrong-directory-control-count"):
                                check()
                    # Counts can include elements outside all recorded subtrees.
                    f[field] = 2
                    self.assert_reading(f)
                    s.reanchor()
                    self.assertFalse(read(s)["unproven"])

    def test_outside_focus_needs_a_position_left_by_the_complete_count(self):
        for menu, (field, key) in product((True, False), (("entry", ui.ENTRY), ("section", ui.SECTION),
                                                         (None, "other-name"))):
            with self.subTest(field=field, menu=menu):
                s, frames = controlled_stream(48)
                f = frames["issued"]
                counted_focus(f, key, menu=menu)
                s.reanchor()
                self.assert_reading(f, conflict=field is not None)
                if field:
                    self.assertEqual(f[field], 1)
                    for check in (s.check, lambda: read(s)):
                        with self.assertRaisesRegex(Blocked, "conflicting-directory-focus"):
                            check()
                    f[field] = 2
                    s.reanchor()
                self.assert_reading(f)
                self.assertEqual(s.check()["states"], 4)
                self.assertFalse(read(s)["unproven"])

    def test_clip_paths_include_unboxed_ancestors_and_preserve_real_gaps(self):
        for shared, gap, extra in product((False, True), (False, True), range(3)):
            with self.subTest(shared=shared, gap=gap, extra=extra):
                s, frames = controlled_stream(48)
                f = frames["release-2"]
                anonymous_popup(f, shared=shared, gap=gap, extra=extra)
                # A single listed intermediate element can contribute at
                # most one layer. A skipped interval has no such bound.
                conflict = extra > 0 and (not gap or shared and extra > 1)
                self.assert_reading(f, conflict=conflict)
                s.reanchor()
                if conflict:
                    for check in (s.check, lambda: read(s)):
                        with self.assertRaisesRegex(Blocked, "conflicting-directory-list"):
                            check()
                else:
                    self.assertEqual(s.check()["states"], 4)
                    self.assertFalse(read(s)["unproven"])

    def test_unboxed_branches_must_admit_one_common_clip_suffix(self):
        for gap, change in product((False, True), ("none", "width", "extra", "vertical")):
            with self.subTest(gap=gap, change=change):
                _, frames = controlled_stream(48)
                f = frames["release-2"]
                anonymous_popup(f)
                d = f["signals"]
                d["panel"].update(port=None, wheel=None)
                # Two later anonymous role=listbox descendants with
                # their own ordinary (non-port) scroll layers.
                list_tree(f, [("menu", None), ("list", "menu"), (0, "menu"), ("popup", 0),
                              ("left", "popup"), (1, "left"), ("right", "popup"), (2, "right")],
                          other_lists=("left", "right"), gaps=("left", "right") if gap else ())
                for i in (1, 2):
                    inner = ["clip", "10", "90", 150+i, 100, "hidden", "scroll", None]
                    outer = ["clip", "10", "90", 160, 100, "hidden", "hidden", None]
                    if change == "width" and i == 2:
                        outer[3] -= 1
                    if change == "vertical":
                        outer[6] = "auto"
                    d["details"][i][9][1] = [inner, outer] + ([deepcopy(outer)] if change == "extra" else [])
                # With direct edges the outer layer has to be the popup,
                # not two independent clips. With gaps either branch can
                # supply an additional scrollable layer below the popup.
                self.assert_reading(f, conflict=not gap and change != "none")

    def test_unboxed_border_hit_does_not_authorize_a_scroll(self):
        for shared, inset in product((False, True), (79, 80, 81)):
            with self.subTest(shared=shared, inset=inset):
                s, frames = controlled_stream(48)
                f = frames["release-2"]
                anonymous_popup(f, shared=shared, inset=inset)
                d = f["signals"]
                self.assert_reading(f)
                self.assertEqual(ui.inspection_step(s.p, 2, s.cat, f, []), ("done", 0))
                self.assertEqual(ui.wheel_inside(d["panel"]), inset <= 80)
                s.reanchor()
                self.assertFalse(read(s)["unproven"])
                for clip in (d["panel"]["port"], *(r[9][1][0] for r in d["details"][1:])):
                    clip[7][-1] = 200
                if shared:
                    d["list"][5] = 200
                self.assert_reading(f)
                if shared or inset > 80:
                    self.assertEqual(ui.inspection_step(s.p, 2, s.cat, f, []), ("unknown", 0))
                    s.reanchor()
                    self.assertIn("presentation/release-2.inspection", read(s)["unproven"])
                else:
                    self.assertEqual(ui.inspection_step(s.p, 2, s.cat, f, []), ("advance", 100))
                d["panel"]["wheel"] = [f["width"], 140]
                self.assert_reading(f, conflict=True)

    def test_empty_popup_wheel_is_checked_at_the_actual_fallback_origin(self):
        # The unrounded surface and the input point can straddle a thin cover.
        for listed, (height, hit, wheel) in product((False, True), (
                (100, True, True), (100, False, False), (101, True, False), (101, False, True),
                (100, True, False), (100, False, True))):
            with self.subTest(listed=listed, height=height, hit=hit, wheel=wheel):
                s, frames = controlled_stream(48)
                f = frames["issued"]
                p = empty_popup(f, listed=listed, height=height, hit=hit, wheel=wheel)
                self.assertEqual((p["fallback"], p["port"]), ("popup", None))
                conflict = height == 100 and hit != wheel
                self.assert_reading(f, conflict=conflict)
                s.reanchor()
                if conflict:
                    for check in (s.check, lambda: read(s)):
                        with self.assertRaisesRegex(Blocked, "conflicting-directory-hit"):
                            check()
                else:
                    self.assertEqual(s.check()["states"], 4)
                    self.assertFalse(read(s)["unproven"])

    def test_first_vertical_clip_cannot_disappear_in_a_gap_or_on_the_list(self):
        for listed, outer in product((False, True), ("auto", "scroll", "overlay", "hidden")):
            with self.subTest(listed=listed, outer=outer):
                _, frames = controlled_stream(48)
                f = frames["issued"]
                p = empty_popup(f, listed=listed, scroll=False, outer=outer)
                self.assert_reading(f)
                if outer != "hidden":
                    self.assertEqual(p["port"][0], "list" if listed else "panel")
                    p["fallback"] = "child"  # Already cached by the measured popup.
                    self.assert_reading(f, conflict=True)
                p.update(fallback=None, port=None, wheel=None)
                self.assert_reading(f, conflict=outer != "hidden")
                if not listed and outer == "auto":
                    # The outer clip could instead be the excluded wrapper
                    # itself when its client area fits. The gap proves no style.
                    f["signals"]["details"][1][9][1] = [
                        ["clip", "10", "20", 160, 32, "auto", "auto", None]]
                    f["signals"]["details"][1][9][2] = []
                    f["surfaces"][1][2] = False
                    self.assert_reading(f)

    def test_fallback_from_unlisted_child_must_read_the_source(self):
        for listed, boxed in product((False, True), repeat=2):
            with self.subTest(listed=listed, boxed=boxed):
                _, frames = controlled_stream(48)
                f = frames["issued"]
                p = empty_popup(f, listed=listed, child=True, boxed=boxed, hit=False, wheel=False)
                self.assert_reading(f)
                self.assertEqual(p["fallback"], "child")
                p["fallback"] = None
                self.assert_reading(f, conflict=True)
                p.update(fallback="child", port=None)
                self.assert_reading(f, conflict=True)
                p["fallback"] = "popup"
                self.assert_reading(f)
                if boxed:
                    # No reference-table descendant, but the title query
                    # proves a child. A title on the popup itself does not.
                    wrapper, popup = f["signals"]["details"]
                    wrapper[3] = popup[3] = ""
                    self.assert_reading(f, conflict=True)
                    popup[2] = ""
                    self.assert_reading(f)
                for invalid in (False, 0, "other"):
                    p["fallback"] = invalid
                    self.assert_reading(f, conflict=True)
                del p["fallback"]
                self.assert_reading(f, conflict=True)

    def test_unboxed_leaf_may_start_a_read_of_an_outer_port(self):
        for listed, child in product((False, True), repeat=2):
            with self.subTest(listed=listed, child=child):
                _, frames = controlled_stream(48)
                f = frames["issued"]
                p = empty_popup(f, listed=listed, child=child, boxed=False, scroll=False)
                self.assertEqual(p["fallback"], "child" if child else "popup")
                self.assert_reading(f)
                p["fallback"] = None
                self.assert_reading(f, conflict=True)

    def test_leaf_can_itself_be_the_only_owned_member_without_a_department_list(self):
        _, frames = controlled_stream(48)
        f = frames["issued"]
        d = f["signals"]
        name = ui.APPROVER+"option-one"
        row = hint_node(f, name, "", role="listbox")
        box = f["boxes"][1]
        box[2:] = [10, 90, 160, 100]
        detail = d["details"][1]
        detail[5:] = [160, 160, 100, 100, geometry(box)]
        # The unboxed namesake is outside the popup. It cannot stand
        # in for the boxed occurrence, or prove another child.
        d["members"] = [row, [name, False, "", None]]
        f.update(choices=[""], fullChoices=["", ""])
        p = d["panel"]
        p.update(fallback="popup", rows=[True, False], wheel=[90, 140])
        self.assert_reading(f)
        p["wheel"] = None
        self.assert_reading(f, conflict=True)
        f["surfaces"][1][2] = False
        self.assert_reading(f)
        detail[1] = "option"
        self.assert_reading(f, conflict=True)
        p["fallback"] = None  # A non-scrolling popup may contain the option.
        self.assert_reading(f)

    def test_source_named_as_a_member_does_not_clip_itself_or_lend_itself_travel(self):
        # The first element child has a title but no box in the queries.
        # A second, hidden member can follow the popup in the owned subtree.
        s, frames = controlled_stream(48)
        f = frames["issued"]
        d = f["signals"]
        name = ui.APPROVER+"option-a"
        row = hint_node(f, name, "", role="listbox")
        f["boxes"][1][2:] = [10, 90, 160, 100]
        wrapper, popup = d["details"]
        wrapper[3] = popup[3] = ""
        popup[5:] = [160, 160, 100, 120, geometry(f["boxes"][1])]
        d["members"] = [row, [name, False, "", None]]
        f.update(choices=[""], fullChoices=["", ""])
        p = d["panel"]
        port = ["panel", "10", "90", 160, 100, "auto", "auto", [0, 0, 160, 120]]
        p.update(fallback="child", port=port, rows=[True, True], wheel=[90, 140])
        self.assert_reading(f)
        self.assertEqual(ui.scroll_owners(d, name, popup[9][1], {}, require, index=1), [])
        s.reanchor()
        self.assertEqual(s.check()["states"], 4)
        self.assertFalse(read(s)["unproven"])
        for item, key, value in ((p, "wheel", None), (p, "fallback", None),
                                 (port, 3, 159), (popup, 1, "option")):
            with self.subTest(key=key):
                saved = item[key]
                item[key] = value
                self.assert_reading(f, conflict=True)
                item[key] = saved
        d["members"].reverse()  # An owned descendant cannot precede this source.
        self.assert_reading(f, conflict=True)

    def test_shown_source_has_one_client_and_one_wheel_across_the_whole_path(self):
        for leaf, cached in ((False, False), (False, True), (True, False)):
            for height in (110, 112):
                with self.subTest(leaf=leaf, cached=cached, height=height):
                    s, frames = controlled_stream(48)
                    f = frames["issued"]
                    panel = outer_source(f, height=height, leaf=leaf, cached=cached)
                    self.assert_reading(f)
                    s.reanchor()
                    self.assertEqual(s.check()["states"], 4)
                    self.assertFalse(read(s)["unproven"])
                    # When the child was boxed, change the cached copy
                    # too. The port must still agree with its source.
                    copies = [panel["port"]]
                    if cached:
                        copies.append(f["signals"]["details"][2][9][1][0])
                    for copy in copies:
                        copy[4] -= 1
                    self.assert_reading(f, conflict=True)
                    for copy in copies:
                        copy[4] += 1
                    panel["wheel"][1] += 1
                    self.assert_reading(f, conflict=True)
                    s.reanchor()
                    for replay in (s.check, lambda: read(s)):
                        with self.assertRaisesRegex(Blocked, "conflicting-directory-hit"):
                            replay()

    def test_unqueried_source_is_distinct_from_a_query_without_a_box(self):
        for cached, (gap, anonymous) in product((False, True), ((True, False), (False, True))):
            with self.subTest(cached=cached, gap=gap, anonymous=anonymous):
                _, frames = controlled_stream(48)
                f = frames["issued"]
                panel = outer_source(f, cached=cached, gap=gap, anonymous=anonymous)
                self.assertEqual(panel["wheel"], [90, 144])
                self.assert_reading(f)  # The measured ancestor's own centre is at 145.
                if gap:
                    # A direct edge removes the only feasible unmeasured
                    # source. Do not lend a wheel to the boxless hint.
                    refs, parents, _ = f["signals"]["list_refs"]
                    parents[refs[4]-1][0] *= -1
                    self.assert_reading(f, conflict=True)

    def test_member_source_requires_the_exact_outer_chain_even_without_a_list(self):
        clip = ["clip", "10", "90", 160, 110, "hidden", "hidden", None]
        automatic = [*clip[:5], "auto", "auto", None]
        for visible, (inner, outer) in product((False, True), (
                ([], []), ([clip], []), ([], [automatic]), ([automatic, clip], [automatic, automatic]))):
            with self.subTest(visible=visible, inner=len(inner), outer=len(outer)):
                _, frames = controlled_stream(48)
                f = frames["issued"]
                path = member_source(f, inner=inner, outer=outer, visible=visible)
                self.assert_reading(f)
                path.append(deepcopy(clip))
                self.assert_reading(f, conflict=True)
                path.pop()
                if outer:
                    path.pop()
                    self.assert_reading(f, conflict=True)
                else:
                    path.insert(0, deepcopy(clip))
                    self.assert_reading(f)

    def test_wheel_hit_outside_the_cached_scope_must_contain_the_popup(self):
        # The scroller is a real but unmeasured element. Its sibling
        # covers the floored point. Neither box query saw a descendant
        # of the scroller, so the single port came from the child read.
        _, frames = controlled_stream(48)
        f = frames["issued"]
        panel = outer_source(f, anonymous=True)
        d = f["signals"]
        sibling = hint_node(f, "note", "")
        clip = ["clip", "10", "90", 160, 110, "auto", "auto", None]
        hint_queries(f, messages=[(node, "DIV", False) for node in
                                  [*(row+[i] for i, row in enumerate(d["messages"])), sibling]])
        list_tree(f, [("menu", None), ("list", "menu"), (0, "menu"), (1, 0), ("popup", 1), (2, 1)])
        box = f["boxes"][2]
        box[2:] = [80, 140, 20, 8]
        d["details"][2][5:] = [20, 20, 8, 8, geometry(box, clips=[clip])]
        self.assert_reading(f, conflict=True)
        panel["wheel"] = None
        self.assert_reading(f)
        box[2] = 110
        d["details"][2][9] = geometry(box, clips=[clip])
        panel["wheel"] = [90, 144]
        self.assert_reading(f)

    def test_wheel_hits_share_one_popup_even_without_a_list_or_a_cached_box(self):
        for query in ("menu", "diagnostic", "alert"):
            words = () if query == "menu" else ("B",)
            for name, changes, conflict in (
                    ("centre", {}, True), ("fragment", {"wheel": (50, 132)}, True),
                    ("covered", {"wheel": None}, False), ("away", {"top": 210}, False),
                    ("different point", {"height": 33}, False), ("inner", {"inner": True}, False),
                    ("enclosing", {"text": "B"}, query == "menu")):
                with self.subTest(query=query, name=name):
                    s, frames = controlled_stream(48)
                    f = frames["issued"]
                    wheel_notice(f, query, words=words, **changes)
                    s.reanchor()
                    self.assert_reading(f, conflict=conflict)
                    if conflict:
                        for check in (s.check, lambda: read(s)):
                            with self.assertRaises(Blocked):
                                check()
                    else:
                        self.assertEqual(s.check()["states"], 4)
                        self.assertFalse(read(s)["unproven"])

    def test_popup_must_fit_all_notices_and_the_complete_menu_query(self):
        _, frames = controlled_stream(48)
        f = frames["issued"]
        diagnostic = wheel_notice(f, "diagnostic", words=("B",), text="B")
        alert = hint_node(f, "status-line", "B", role="alert")
        f["boxes"][-1][2:] = f["boxes"][1][2:]
        d = f["signals"]
        d["details"][-1][5:] = deepcopy(d["details"][1][5:])
        hint_queries(f, diagnostic=diagnostic, alerts=[alert])
        self.assert_reading(f)  # Both boxes can enclose the same popup.
        alert[2] = ""
        hint_queries(f, diagnostic=diagnostic, alerts=[alert])
        self.assert_reading(f, conflict=True)
        # A strict descendant sees the port. It can be a sibling of the
        # unboxed member while the diagnostic still encloses both.
        d["details"][-1][9][1] = [deepcopy(d["panel"]["port"])]
        d["panel"]["fallback"] = None
        self.assert_reading(f)
        diagnostic[2] = ""
        hint_queries(f, diagnostic=diagnostic, alerts=[alert])
        self.assert_reading(f, conflict=True)

    def test_leaf_popup_role_survives_empty_and_unboxed_queries(self):
        _, frames = controlled_stream(48)
        f = frames["issued"]
        wheel_notice(f, "menu", leaf=True)
        self.assert_reading(f, conflict=True)
        f["signals"]["panel"]["wheel"] = None
        self.assert_reading(f)

        _, frames = controlled_stream(48)
        f = frames["issued"]
        d = f["signals"]
        row = [ui.APPROVER+"option-a", False, "B", None]
        d["members"] = [row]
        f.update(selected="B", fullChoices=["B"])
        hint_queries(f, messages=[(row, "SPAN", False)])
        d["panel"].update(rows=[True], fallback="popup")
        self.assert_reading(f, conflict=True)  # The only member must itself be the listbox.
        d["panel"].update(fallback="child", port=["panel", "10", "90", 160, 100, "auto", "auto", [0, 0, 160, 100]])
        self.assert_reading(f)  # The menu can be under the listbox.

    def test_menu_crossing_the_source_boundary_also_needs_a_listbox(self):
        _, frames = controlled_stream(48)
        f = frames["issued"]
        d = f["signals"]
        caption = wheel_notice(f, "menu", words=("B",), wheel=None)
        self.assert_reading(f)  # The caption can be in a separate menu.
        hint_queries(f, messages=[(caption, "DIV", False), (d["members"][0], "SPAN", False)])
        self.assert_reading(f, conflict=True)  # A descendant of the popup shares the same menu.
        d["details"][1][9][1] = [deepcopy(d["panel"]["port"])]
        d["panel"]["fallback"] = None
        self.assert_reading(f)  # Now the entire menu can be inside.

    def test_leaf_floor_can_coincide_with_one_fragment_but_not_the_surface(self):
        _, frames = controlled_stream(48)
        f = frames["issued"]
        p = empty_popup(f, height=101)
        box = f["boxes"][1]
        box[4] = 156
        clip = ["clip", "10", "92", 104, 64, "auto", "auto", None]
        detail = f["signals"]["details"][1]
        detail[5:7] = [156, 156]
        detail[9] = geometry(box, clips=[clip])
        points = list(ui.sampled_points(f, detail))
        self.assertEqual((points[0], points[-1]), ((88, 140.5), (88, 140)))
        p["wheel"] = [88, 140]
        self.assert_reading(f)
        p["wheel"] = None
        self.assert_reading(f, conflict=True)
        detail[9][2][-1] = False
        self.assert_reading(f)

    def test_first_diagnostic_and_scroll_target_reconcile_from_originals(self):
        wrong = ("diagnostic-late", "diagnostic-swap", "shared-missing", "split-missing",
                 "wheel-offset", "wheel-absent")
        for case in (*wrong, "diagnostic-first", "diagnostic-other", "diagnostic-alert",
                     "shared-live", "split-live", "shared-hidden", "split-hidden",
                     "wheel-taller", "wheel-covered", "scroll-inner"):
            with self.subTest(case=case):
                s, frames = controlled_stream(48)
                f = frames["release-2"]
                scroll_read(f, case)
                s.reanchor()
                self.assert_reading(f, conflict=case in wrong)
                if case in wrong:
                    for check in (s.check, lambda: read(s)):
                        with self.assertRaisesRegex(Blocked, "conflicting-directory-(list|hit)"):
                            check()
                else:
                    self.assertEqual(s.check()["states"], 4)
                    self.assertFalse(read(s)["unproven"])

    def test_scroller_wheel_uses_the_same_element_and_only_the_same_hit_parameters(self):
        for kind, mode in product(("shared", "split"), ("auto", "overlay", "scroll")):
            with self.subTest(kind=kind, mode=mode):
                _, frames = controlled_stream(48)
                f = frames["release-2"]
                scroll_read(f, kind+"-live")
                d = f["signals"]
                details, panel = d["details"], d["panel"]
                for layer in (panel["port"], details[1][9][1][0], details[2][9][1][0]):
                    layer[6] = mode
                self.assert_reading(f)
                f["surfaces"][3][2] = False
                self.assert_reading(f, conflict=True)
                # A fractional centre and its floor can straddle a thin
                # occluder. Both hit/miss orientations are realizable.
                details[3][9][3][1] = "90.25"
                for layer in (panel["port"], details[1][9][1][0], details[2][9][1][0]):
                    layer[2] = "90.25"
                self.assert_reading(f)
                panel["wheel"] = None
                f["surfaces"][3][2] = True
                self.assert_reading(f)
                panel["wheel"] = [90, 141]
                self.assert_reading(f, conflict=True)
                panel["wheel"] = [90, 140]
                f["surfaces"][3][1] = "hidden"
                d["messages"][1][1] = False
                self.assert_reading(f, conflict=True)
                panel["wheel"] = None
                self.assert_reading(f)

    def test_shared_list_and_nested_ports_do_not_lend_scroll_distance(self):
        _, frames = controlled_stream(48)
        f = frames["release-2"]
        scroll_read(f, "shared-live")
        d = f["signals"]
        self.assertEqual(ui.scroll_owners(d, f["boxes"][1][0], d["details"][1][9][1], {}, require, index=1), [])
        for change in ("offset", "size", "kind", "outside"):
            other = deepcopy(f)
            value = other["signals"]
            if change == "offset":
                value["panel"]["port"][1] = "11"
            elif change == "size":
                value["list"][3] += 1
            elif change == "kind":
                value["panel"]["port"][0] = "panel"
            else:
                value["panel"]["port"][6] = "hidden"
            self.assert_reading(other, conflict=True)

        # The menu's scrollable list encloses a different panel. Both
        # clips apply but only the panel can supply travel for a member.
        _, frames = controlled_stream(48)
        f = frames["release-2"]
        scroll_read(f, "split-live")
        d = f["signals"]
        outer = ["list", "0", "0", 320, 85, "hidden", "auto", [0, 0, 320, 600]]
        d["list"][2:6] = [320, 320, 85, 600]
        d["message_nodes"][0][1] = True
        d["panel"]["wheel"] = None
        for i, detail in enumerate(d["details"]):
            detail[9][1].append(deepcopy(outer))
            if i:
                f["surfaces"][i][2] = False
                detail[9][2] = []
        list_tree(f, [("menu", None), ("list", "menu"), (0, "list"), (3, 0), (1, 3), (2, 3)], popup=3)
        self.assert_reading(f)
        self.assertEqual(observations.layout(f)[1][1:], (False, False, False))
        d["panel"]["port"] = outer
        self.assert_reading(f, conflict=True)

    def test_list_focus_and_scroll_permission_follow_the_actual_shared_node(self):
        for case, name, scope in (("shared-live", "caption", "inside"),
                                  ("split-live", ui.PICKER+"menu", "other")):
            with self.subTest(case=case):
                s, frames = controlled_stream(48)
                f = frames["release-2"]
                scroll_read(f, case)
                d = f["signals"]
                f.update(focused=name, focused_tag="DIV")
                d.update(list_focus=True)
                for focus in ("input", "body", "inside", "other"):
                    d["panel"]["focus"] = focus
                    self.assert_reading(f, conflict=focus != scope)
                d["panel"]["focus"] = scope
                s.reanchor()
                self.assertFalse(read(s)["unproven"])

        s, frames = controlled_stream(48)
        f = frames["release-2"]
        scroll_read(f, "shared-live")
        d = f["signals"]
        d["list"][5] = d["details"][3][8] = d["panel"]["port"][7][3] = 200
        for detail in d["details"][1:3]:
            detail[9][1][0][7][3] = 200
        self.assert_reading(f)
        self.assertEqual(ui.inspection_step(s.p, 2, s.cat, f, []), ("unknown", 0))
        s.reanchor()
        self.assertIn("presentation/release-2.inspection", read(s)["unproven"])

    def test_wheel_at_a_confirmed_border_centre_does_not_authorize_client_travel(self):
        s, frames = controlled_stream(48)
        f = frames["release-2"]
        scroll_read(f, "split-live")
        d = f["signals"]
        # A thick left border. Both rows are inside the client area,
        # while elementFromPoint at the border centre hits the parent.
        d["details"][3][5:7] = [60, 60]
        port = d["panel"]["port"]
        port[1], port[3], port[7][2] = "110", 60, 60
        for i in (1, 2):
            box = f["boxes"][i]
            box[2], box[4] = 110, 60
            d["details"][i][5:7] = [60, 60]
            d["details"][i][9] = geometry(box, clips=[deepcopy(port)])
        self.assert_reading(f)
        self.assertEqual(ui.inspection_step(s.p, 2, s.cat, f, []), ("done", 0))
        d["details"][3][8] = port[7][3] = 200
        for detail in d["details"][1:3]:
            detail[9][1][0][7][3] = 200
        self.assert_reading(f)
        self.assertEqual(ui.inspection_step(s.p, 2, s.cat, f, []), ("unknown", 0))
        d["panel"]["wheel"] = [140, 140]  # In the client area, but never sampled.
        self.assert_reading(f, conflict=True)

    def test_scroll_lookup_stops_before_wrapper_and_at_first_vertical_layer(self):
        _, frames = controlled_stream(48)
        f = frames["release-2"]
        scroll_read(f, "split-hidden")
        d = f["signals"]
        rows = [detail[9] for detail in d["details"][1:]]
        refs, parents, _ = d["list_refs"]
        parents[refs[4]-1][0] *= -1  # Unmeasured elements between the popup and wrapper.
        upper = ["panel", "10", "90", 160, 100, "hidden", "auto", [0, 0, 160, 100]]
        for row in rows:
            row[1].append(deepcopy(upper))
        d["panel"].update(port=upper, wheel=[90, 141])
        self.assert_reading(f)  # The unmeasured ancestor need not have the popup's centre.
        for row in rows:
            row[1].insert(-1, ["clip", "10", "90", 160, 100, "hidden", "hidden", None])
        self.assert_reading(f)
        for row in rows:
            row[1][-2][6] = "auto"
        self.assert_reading(f, conflict=True)  # The chosen port would skip a nearer scroller.
        d["panel"].update(port=None, wheel=None)
        for row in rows:
            row[1].pop()
        self.assert_reading(f, conflict=True)  # This clip cannot be the 160 x 32 wrapper.
        for index, row in enumerate(rows, 1):
            row[1][-1] = ["clip", "10", "20", 160, 32, "hidden", "auto", None]
            row[2] = []
            f["surfaces"][index][2] = False
        self.assert_reading(f)

    def test_skipped_scroll_ancestor_cannot_cross_a_direct_sibling_even_without_a_box(self):
        _, frames = controlled_stream(48)
        f = frames["release-2"]
        scroll_read(f, "split-hidden")
        d = f["signals"]
        port = ["panel", "10", "90", 160, 100, "hidden", "auto", [0, 0, 160, 100]]
        for detail in d["details"][1:]:
            detail[9][1].append(deepcopy(port))
        d["panel"].update(port=port, wheel=[90, 141])
        extra = hint_node(f, "caption", "", role="region")
        box = f["boxes"][-1]
        box[2:] = [15, 92, 10, 4]
        d["details"][-1][5:] = [10, 10, 4, 4, geometry(box, clips=[deepcopy(port)])]
        notices = [([f["boxes"][i][0], True, f["selected"], i], "DIV", False) for i in (0, 3)]
        hint_queries(f, messages=notices + [(["subnote", False, "", None], "SPAN", False),
                                             (extra, "DIV", False)])
        for gaps in ((3, "h2", 4), (3, 4), (3, "h2")):
            with self.subTest(gaps=gaps):
                list_tree(f, [("menu", None), ("list", "menu"), (0, "menu"), (3, 0),
                              (1, 3), (2, 3), ("h2", 0), (4, 0)], popup=3, gaps=gaps)
                self.assert_reading(f, conflict=len(gaps) != 3)

    def test_scroller_client_insets_and_leaf_popup_without_a_port(self):
        _, frames = controlled_stream(48)
        f = frames["release-2"]
        scroll_read(f, "split-live")
        d = f["signals"]
        for x, conflict in (("11", False), ("9", True), ("10.25", True)):
            for clip in (d["panel"]["port"], *(detail[9][1][0] for detail in d["details"][1:3])):
                clip[1], clip[3] = x, 158
            d["details"][3][5] = 158
            self.assert_reading(f, conflict=conflict)

        # With no children the collector's fallback starts above the
        # popup. The wheel still comes from that popup's own bounds.
        for group in (f["boxes"], f["surfaces"], d["details"]):
            del group[1:3]
        f.update(selected="", choices=[], fullChoices=[])
        d["members"] = []
        d["panel"].update(port=None, rows=[], fallback="popup")
        hint_queries(f, messages=[([name, True, "", i], "DIV", False)
                                  for i, (name, *_) in enumerate(f["boxes"])])
        list_tree(f, [("menu", None), ("list", "menu"), (0, "menu"), (1, 0)], popup=1)
        self.assert_reading(f)
        d["panel"]["wheel"] = [90, 141]
        self.assert_reading(f, conflict=True)
        d["panel"]["wheel"] = None
        self.assert_reading(f, conflict=True)
        d["panel"]["fallback"] = None
        self.assert_reading(f)

    def test_popup_can_itself_be_the_list_without_lending_travel_to_members(self):
        _, frames = controlled_stream(48)
        f = frames["release-2"]
        d = f["signals"]
        d.update(list=[0, 0, 60, 60, 15, 15, "listbox"], list_owner=["caption", "DIV"])
        wrapper = [ui.APPROVER+"select", True, f["selected"], 0]
        popup = hint_node(f, "caption", f["selected"], role="listbox")
        hint_queries(f, messages=[(wrapper, "DIV", False), (popup, "DIV", False)])
        list_tree(f, [("menu", None), (0, "menu"), (3, 0), (1, 3), (2, 3)], first=3, owner=3, popup=3)
        clip = ["list", "3", "117", 60, 15, "visible", "visible", [0, 0, 60, 15]]
        self.assert_reading(f, conflict=True)
        for i in (1, 2):
            d["details"][i][9][1] = [clip]
        self.assert_reading(f)
        self.assertEqual(ui.scroll_owners(d, f["boxes"][1][0], [clip], {}, require, index=1), [])
        d["panel"]["rows"][1] = False
        self.assert_reading(f, conflict=True)

    def test_list_path_reconciles_direct_clips_titles_and_hits_with_the_same_parent(self):
        f = Stream(213).row("view")["state"]
        d = f["signals"]
        d.update(list=[0, 0, 60, 60, 15, 15, "listbox"], list_owner=[ui.PICKER+"menu", "DIV"])
        clip = ["list", "3", "57", 60, 15, "visible", "visible", [0, 0, 60, 15]]
        extra = ["clip", "3", "57", 60, 15, "hidden", "visible", None]
        a = hint_node(f, "same", "text", clips=[clip])
        b = hint_node(f, "same", "text", clips=[extra, clip])
        f["boxes"][1][2:] = f["boxes"][0][2:]
        d["details"][1][9] = geometry(f["boxes"][1], clips=[extra, clip])
        hint_queries(f, messages=[(a, "DIV", True), (b, "SPAN", False)])
        parents = [("menu", None), ("list", "menu"), (0, "list"), (1, 0)]
        list_tree(f, parents)
        self.assert_reading(f)
        f["surfaces"][0][2] = False
        self.assert_reading(f, conflict=True)
        f["surfaces"][0][2] = True
        d["details"][1][2:4] = ["", ""]
        self.assert_reading(f, conflict=True)
        d["details"][0][3] = ""
        self.assert_reading(f)
        extra[3] -= 1
        self.assert_reading(f, conflict=True)
        # A skipped element, unlike a direct parent, can supply a different clip.
        list_tree(f, parents, gaps=(1,))
        self.assert_reading(f)
        d["message_nodes"][1][1] = True
        d["details"][1][9][1] = [clip]
        list_tree(f, parents[:-1]+[(1, "list")])
        self.assert_reading(f, conflict=True)  # siblings cannot both own one sampled point
        f["surfaces"][1][2] = False
        d["details"][1][9][2] = [False]*4
        self.assert_reading(f)

    def test_menu_coverage_and_titles_need_one_common_text_placement(self):
        conflicts = ("menu", "title", "empty-title", "inner-title", "joint")
        alternatives = ("listed", "option", "unboxed", "disjoint", "own-title", "prior-title",
                        "joint-listed", "joint-title", "joint-later")
        for n in (48, 183):
            for case in (*conflicts, *alternatives):
                with self.subTest(n=n, case=case):
                    s, frames = controlled_stream(n)
                    f = frames["release-2"]
                    shared_read(s, f, case)
                    s.reanchor()
                    self.assert_reading(f, conflict=case in conflicts)
                    if case in conflicts:
                        for check in (s.check, lambda: read(s)):
                            with self.assertRaisesRegex(Blocked, "conflicting-directory-(title|text)"):
                                check()
                    else:
                        self.assertEqual(s.check()["states"], 4)
                        self.assertFalse(read(s)["unproven"])

    def test_menu_and_title_queries_cover_empty_intervening_nodes(self):
        for issue in ("omitted", "title", "listbox"):
            with self.subTest(issue=issue):
                s, frames = controlled_stream(48)
                f = frames["issued"]
                member_text(s, f, "abcd", [("abcd", []), ("", None), ("", []), ("bc", None)])
                d = f["signals"]
                a, _, b, _ = d["members"]
                outer, inner = (d["details"][r[3]] for r in (a, b))
                if issue == "title":
                    d["details"][0][3] = "earlier"
                    inner[2:4] = ["", ""]
                else:
                    outer[1], inner[1] = "status", None
                    hint_queries(f, messages=[(a, "DIV", False)])
                    if issue == "listbox":
                        inner[1] = "listbox"
                self.assert_reading(f, conflict=True)
                f["selected"] += "bc"
                self.assert_reading(f)  # Both empty nodes may be outside A.
                f["selected"] = "abcd"
                if issue == "title":
                    outer[3] = ""
                else:
                    hint_queries(f, messages=[(a, "DIV", False), (b, "DIV", False)])
                    if issue == "listbox":
                        self.assert_reading(f, conflict=True)  # Missing the list itself.
                        # The first listbox can be an earlier anonymous
                        # element in the menu, distinct from this member.
                        d.update(list=[0, 0, 0, 0, 0, 0, "listbox"], list_owner=[ui.PICKER+"menu", "DIV"])
                        list_tree(f, [(0, None), ("popup", 0), ("menu", "popup"), ("list", "menu"),
                                      (1, "menu"), ("m1", 1), (2, 1), ("m3", 1)])
                self.assert_reading(f)

    def test_unboxed_alerts_share_the_covered_member_interval(self):
        for whole, alerts, notices, valid in (
                ("uvwx", 1, 0, False), ("uvwx", 2, 0, False), ("uvwx", 1, 1, True),
                ("uvwx", 2, 1, False), ("uvwx", 2, 2, True), ("uvwxvw", 1, 0, True),
                ("uvwxvw", 2, 0, True)):
            with self.subTest(whole=whole, alerts=alerts, notices=notices):
                s, frames = controlled_stream(48)
                f = frames["issued"]
                member_text(s, f, whole, [("uvwx", []), ("vw", None), ("vw", None)])
                a, *twins = f["signals"]["members"]
                f["signals"]["details"][a[3]][1] = "status"
                messages = [(a, "DIV", False)] + [(r, "SPAN", False) for r in twins[:notices]]
                hint_queries(f, messages=messages, alerts=twins[:alerts])
                self.assert_reading(f, conflict=not valid)

    def test_global_warnings_have_distinct_eligible_member_positions(self):
        # Build legal words from actual role assignments. A child can be
        # an alert, the owned leaf itself is a listbox. Nothing observes
        # which of the otherwise identical external occurrences was used.
        _, frames = controlled_stream(48)
        f = frames["issued"]
        for order in ("a", "aa", "aba", "aab", "abba"):
            words = list(product((False, True), repeat=len(order)))
            for owner in (None, *range(len(order))):
                for leaf in (False, True):
                    legal = {"".join(k for k, alert in zip(order, roles) if alert)
                             for roles in words if not leaf or owner is None or not roles[owner]}
                    for size in range(len(order)+1):
                        for letters in product("ab", repeat=size):
                            warnings = "".join(letters)
                            with self.subTest(order=order, owner=owner, leaf=leaf, warnings=warnings):
                                member_alerts(f, order, owner, warnings, leaf=leaf)
                                self.assert_reading(f, conflict=warnings not in legal)

    def test_leaf_role_is_shared_by_the_stream_and_the_alert_projection(self):
        for order, owner, warnings, peer, valid in (
                ("a", 0, "a", None, False), ("aa", 0, "a", None, True), ("aa", 0, "aa", None, False),
                ("aaa", 1, "aa", None, True), ("aaa", 1, "a", "a", True), ("aaa", 1, "aa", "a", False),
                ("aab", 1, "ab", None, True), ("aab", 1, "aa", None, False)):
            with self.subTest(order=order, owner=owner, warnings=warnings, peer=peer):
                s, frames = controlled_stream(48)
                f = frames["issued"]
                member_alerts(f, order, owner, warnings, following=peer)
                s.reanchor()
                self.assert_reading(f, conflict=not valid)
                if valid:
                    self.assertEqual(s.check()["states"], 4)
                    self.assertFalse(read(s)["unproven"])
                else:
                    for check in (s.check, lambda: read(s)):
                        with self.assertRaisesRegex(Blocked, "conflicting-directory-tree"):
                            check()

    def test_leaf_focus_needs_one_compatible_occurrence_not_just_an_inside_name(self):
        # Enumerate the possible active elements. The leaf itself has role
        # listbox. A different occurrence can wrap an anonymous active
        # element. Without list_refs its exact location remains unobserved.
        _, frames = controlled_stream(48)
        for menu, twin, popup_tag in product((None, "first", "later"),
                                              (None, "before", "after", "outside"), ("DIV", "INPUT")):
            namesake = twin and (not menu or twin != "outside")
            for chooser, tag, active in ((True, "INPUT", False), (False, "DIV", False),
                                         (False, "INPUT", False), (False, "SPAN", False),
                                         (False, popup_tag, True)):
                if active and not menu:
                    continue
                self_focus = not chooser and (not menu or tag == popup_tag) and active == (menu == "first")
                with self.subTest(menu=menu, twin=twin, popup=popup_tag, chooser=chooser, tag=tag, active=active):
                    f = deepcopy(frames["issued"])
                    popup_focus(f, menu=menu, twin=twin, chooser=chooser, tag=tag, popup_tag=popup_tag,
                                active=active)
                    self.assert_reading(f, conflict=not (self_focus or namesake and not active))

    def test_popup_identity_follows_the_recorded_fallback_and_not_the_member_count(self):
        for menu in (None, "first", "later"):
            s, frames = controlled_stream(48)
            f = frames["issued"]
            popup_focus(f, menu=menu, chooser=True, child=True)
            panel = f["signals"]["panel"]
            for origin in ("child", "popup", None):
                panel["fallback"] = origin
                if origin is None:
                    panel.update(port=None, wheel=None)
                s.reanchor()
                self.assert_reading(f, conflict=origin == "popup")
                if origin == "popup":
                    for check in (s.check, lambda: read(s)):
                        with self.assertRaisesRegex(Blocked, "conflicting-directory-focus"):
                            check()
                else:
                    self.assertEqual(s.check()["states"], 4)
                    self.assertFalse(read(s)["unproven"])

    def test_alert_cannot_use_an_ineligible_position_inside_its_search_interval(self):
        # The menu brackets the first a. If omitted, it cannot be an
        # alert. The non-alert sibling needs one of the last two a's.
        # The middle a can fill the shortfall only as a child.
        _, frames = controlled_stream(48)
        f = frames["issued"]
        for listed, count, peer, leaf, valid in (
                (False, 2, True, True, False), (True, 2, True, True, True),
                (False, 2, True, False, True), (False, 1, True, True, True), (False, 2, False, True, True)):
            with self.subTest(listed=listed, count=count, peer=peer, leaf=leaf):
                member_alerts(f, "xayaaa", 3, "", leaf=leaf)
                x, a, y, _, sibling, _ = f["signals"]["members"]
                menu = [x, a, y] if listed else [x, y]
                hint_queries(f, messages=[(r, "DIV", False) for r in menu], alerts=[a]*count,
                             following=sibling if peer else None)
                self.assert_reading(f, conflict=not valid)

    def test_alert_slot_and_text_bind_even_for_hidden_namesakes(self):
        _, frames = controlled_stream(48)
        f = frames["issued"]
        member_alerts(f, "aaa", 0, "")
        d = f["signals"]
        popup, _, other = d["members"]
        hidden = hint_node(f, popup[0], "B", role="alert")
        hidden[1] = False
        d["members"][1] = hidden
        f["choices"] = ["B"]
        f["surfaces"][1][1:3] = ["hidden", False]
        d["details"][1][9][2] = [False]*4
        for alerts, valid in (([hidden], True), ([hidden, other], True), ([popup, hidden], False),
                              ([hidden, hidden], False), ([other], False)):
            with self.subTest(alerts=alerts):
                hint_queries(f, alerts=alerts)
                self.assert_reading(f, conflict=not valid)
        other[2] = f["fullChoices"][2] = "C"
        hint_queries(f, alerts=[hidden, popup])
        self.assert_reading(f, conflict=True)
        hint_queries(f, alerts=[hidden, other])
        self.assert_reading(f)

    def test_only_resolved_leaf_occurrence_is_excluded_with_or_without_local_ids(self):
        _, frames = controlled_stream(48)
        f = frames["issued"]
        member_alerts(f, "aa", 0, "a")
        self.assert_reading(f)
        d = f["signals"]
        d.update(list=[0, 0, 160, 160, 32, 32, "listbox"], list_owner=[ui.PICKER+"menu", "DIV"])
        for alias in ("m0", "m1"):
            list_tree(f, [(0, None), ("m0", 0), ("m1", None), ("menu", None), ("list", "menu")],
                      popup="m0", other_lists=("m0",), gaps=("m0",), aliases={0: alias})
            self.assert_reading(f, conflict=alias == "m0")

    def test_menu_cannot_skip_boxes_between_all_possible_endpoints(self):
        # The notice p could refer to either unboxed namesake. An
        # unlisted, boxed non-option d cannot lie between it and q.
        for layout in ("ppdq", "pdpq", "qdpp", "qpdp", "ppq", "qpp"):
            with self.subTest(layout=layout):
                s, frames = controlled_stream(48)
                f = frames["issued"]
                member_text(s, f, layout, [(k, None if k == "p" else []) for k in layout])
                d = f["signals"]
                for detail in d["details"][1:]:
                    detail[1] = None
                marks = "qp" if layout.startswith("q") else "pq"
                hint_queries(f, messages=[(d["members"][layout.index(k)], "SPAN", False) for k in marks])
                self.assert_reading(f, conflict=layout in ("ppdq", "qdpp"))

    def test_next_sibling_and_alert_cannot_both_use_the_one_external_occurrence(self):
        for whole, listed, peer, valid in (("uvwx", False, True, False), ("uvwxvw", False, True, True),
                                           ("uvwx", True, True, True), ("uvwx", False, False, True)):
            with self.subTest(whole=whole, listed=listed, peer=peer):
                s, frames = controlled_stream(48)
                f = frames["issued"]
                member_text(s, f, whole, [("uvwx", []), ("vw", None), ("vw", None)])
                d = f["signals"]
                d["panel"]["rows"][-1] = False
                a, child, external = d["members"]
                d["details"][a[3]][1] = "status"
                messages = [(a, "DIV", False)] + ([(child, "SPAN", False)] if listed else [])
                hint_queries(f, messages=messages, alerts=[child], following=external if peer else None)
                self.assert_reading(f, conflict=not valid)

    def test_menu_query_skips_an_option_but_not_its_descendants(self):
        s, frames = controlled_stream(48)
        f = frames["issued"]
        member_text(s, f, "abcdef", [("abcdef", []), ("bcde", []), ("cd", [])])
        d = f["signals"]
        notice, option, child = d["members"]
        d["details"][notice[3]][1] = "status"
        d["details"][child[3]][1] = None
        hint_queries(f, messages=[(notice, "DIV", False)])
        self.assert_reading(f, conflict=True)
        hint_queries(f, messages=[(notice, "DIV", False), (child, "SPAN", False)])
        self.assert_reading(f)
        d["details"][option[3]][1] = "status"
        self.assert_reading(f, conflict=True)

    def test_department_alerts_and_notices_use_the_same_ordered_occurrences(self):
        f = Stream(213).row("view")["state"]
        twin, a, b = ([ui.PICKER+"option-"+k, False, k, None] for k in ("x", "a", "b"))
        f["signals"]["options"] = [r[:3] for r in (twin, a, twin, b, twin)]
        for inside, count, valid in ((False, 2, True), (False, 3, False), (True, 3, True)):
            with self.subTest(inside=inside, count=count):
                rows = [a, twin, b] if inside else [a, b]
                hint_queries(f, messages=[(r, "DIV", False) for r in rows], alerts=[twin]*count)
                self.assert_reading(f, conflict=not valid)

    def test_all_small_menu_and_alert_projections_share_one_ordered_interval(self):
        # Independently project one menu around a contiguous run of
        # unboxed, repeated names. The menu can omit an option, but it
        # cannot omit an alert. Any feasible projection is a valid witness.
        order = "ababa"
        legal = set()
        for lo, hi in combinations_with_replacement(range(len(order)+1), 2):
            for roles in product(("option", "status", "alert"), repeat=len(order)):
                notices = "".join(order[i] for i in range(lo, hi) if roles[i] != "option")
                alerts = "".join(key for key, role in zip(order, roles) if role == "alert")
                legal.add((notices, alerts))

        def row(key):
            return [ui.PICKER+"option-"+key, False, key, None]

        f = Stream(213).row("view")["state"]
        f["signals"]["options"] = [row(k)[:3] for k in order]
        for notices, alerts in product(sorted({a for a, _ in legal}), sorted({b for _, b in legal})):
            with self.subTest(notices=notices, alerts=alerts):
                hint_queries(f, messages=[(row(k), "SPAN", False) for k in notices],
                             alerts=[row(k) for k in alerts])
                self.assert_reading(f, conflict=(notices, alerts) not in legal)

    def test_hit_orientation_respects_titles_without_assuming_hint_append_order(self):
        for named in (True, False):
            with self.subTest(named=named):
                f = Stream(213).row("view")["state"]
                hint_node(f, ui.PICKER+"outer", "", role="option")
                second = hint_node(f, ui.PICKER+"inner" if named else "extra", "", role="status")
                hint_queries(f, messages=[(second, "DIV", False)])
                f["boxes"][1][2:] = f["boxes"][0][2:]
                a, b = f["signals"]["details"]
                b[9] = geometry(f["boxes"][1])
                b[2:4] = ["name"]*2
                self.assert_reading(f, conflict=named)  # An appended hint may enclose the option.
                a[3] = "previous"
                self.assert_reading(f)

    def test_title_crosses_an_unboxed_node_and_an_ancestor_without_text(self):
        for whole, title, valid in (("pabcd", None, False), ("pabcdbc", None, True),
                                    ("pabcd", "inner", True)):
            with self.subTest(whole=whole, title=title):
                s, frames = controlled_stream(48)
                f = frames["issued"]
                d = f["signals"]
                outer = hint_node(f, ui.PICKER+"holder", "unread")[3]
                member_text(s, f, whole, [("p", []), ("abcd", None), ("", []), ("bc", [])])
                d["details"][0][2:4] = ["wrapper"]*2
                d["details"][outer][3] = title
                d["details"][-1][2:4] = ["inner"]*2
                # The empty row and holder share a hit. The intervening
                # unboxed member is necessarily inside the holder, too.
                empty = d["members"][-2]
                slot = empty[3]
                empty[1] = True
                f["surfaces"][slot][1:3] = ["visible", True]
                f["boxes"][outer][2:] = f["boxes"][slot][2:]
                for i in (outer, slot):
                    d["details"][i][9] = geometry(f["boxes"][i])
                self.assert_reading(f, conflict=not valid)

    def test_shared_hit_or_partial_text_overlap_rechecked_from_originals(self):
        for order in (48, 183):
            for case in ("centres", "fragments", "safe-option", "cross", "nested", "later",
                         "gap", "suffix", "repeat", "boxless"):
                with self.subTest(order=order, case=case):
                    s, frames = controlled_stream(order)
                    f = frames["release-2"]
                    shared_read(s, f, case)
                    s.reanchor()
                    conflict = case not in ("nested", "later", "suffix", "repeat", "boxless")
                    self.assert_reading(f, conflict=conflict)
                    if conflict:
                        for operation in (s.check, lambda: read(s)):
                            with self.assertRaisesRegex(Blocked, "conflicting-directory-(hit|text)"):
                                operation()
                    else:
                        self.assertEqual(s.check()["states"], 4)
                        self.assertFalse(read(s)["unproven"])

    def test_text_nesting_must_fit_the_whole_document_interval(self):
        outer = ["clip", "0", "0", 320, 500, "hidden", "hidden", None]
        inner = ["clip", "0", "0", 310, 400, "clip", "clip", None]
        a, ab = [outer], [inner, outer]
        for whole, parts, valid in (
                # A missing suffix anywhere in either forced subtree matters,
                # even with an unboxed endpoint and several empty namesakes.
                ("abcd", [("abcd", a), ("", None), ("", []), ("", ab), ("bc", None)], False),
                ("abcd", [("abcd", a), ("", a), ("", ab), ("", None), ("bc", ab)], True),
                ("abcd", [("abcd", a), ("bc", ab), ("", a), ("c", None)], False),
                ("abcd", [("abcd", a), ("bc", ab), ("", ab), ("c", None)], True),
                ("abcd", [("abcd", a), ("", [outer, inner]), ("bc", a)], False),
                ("abcd", [("abcd", a), ("", [inner]), ("bc", None)], False),
                ("abcd", [("abcd", None), ("", []), ("bc", None)], True),
                ("abcd", [("abcd", None), ("", []), ("bc", a)], True),
                ("abcd", [("abcd", a), ("", None), ("bc", [])], False),
                # Empty strings do not force containment. Equal captions do
                # only when there is no disjoint way to place the occurrences.
                ("", [("", a), ("", []), ("", None)], True),
                ("abcd", [("", []), ("abcd", a), ("bc", None), ("", [])], True),
                ("abcd", [("abcd", a), ("", []), ("abcd", None)], False),
                ("abcdabcd", [("abcd", a), ("", []), ("abcd", None)], True),
                ("abab", [("abab", a), ("", []), ("ab", None)], False),
                ("ababab", [("abab", a), ("", []), ("ab", None)], True),
                ("ababa", [("abab", a), ("", []), ("ab", None)], False),
                # The duplicate must actually fit before the next word.
                ("abcdXbc", [("abcd", a), ("", []), ("bc", None), ("X", None)], False),
                ("abcdbcX", [("abcd", a), ("", []), ("bc", None), ("X", None)], True),
                ("abcd", [("abcd", a), ("", []), ("", a)], True)):
            with self.subTest(whole=whole, parts=parts):
                s, frames = controlled_stream(48)
                f = frames["issued"]
                member_text(s, f, whole, parts)
                self.assert_reading(f, conflict=not valid)

    def test_member_text_order_includes_other_named_boxes_but_not_unordered_reads(self):
        clip = ["clip", "0", "0", 320, 500, "hidden", "hidden", None]
        for end_box in (None, [clip]):
            with self.subTest(end_box=end_box):
                s, frames = controlled_stream(48)
                f = frames["issued"]
                member_text(s, f, "abcd", [("abcd", [clip])])
                # This box is in the named query. Its text was not sampled.
                slot = hint_node(f, ui.PICKER+"note", "")[3]
                member_text(s, f, "", [("bc", end_box)])
                # Without a box on the last member the note could follow
                # both members. Its append index alone cannot order them.
                self.assert_reading(f, conflict=end_box is not None)
                f["signals"]["details"][slot][9][1] = [clip]
                self.assert_reading(f)

    def test_text_enclosure_preserves_hits_on_an_empty_intervening_node(self):
        s, frames = controlled_stream(48)
        f = frames["issued"]
        member_text(s, f, "abcd", [("abcd", []), ("", []), ("bc", None)])
        a, b, _ = f["signals"]["members"]
        # B is visible. A may be hidden with a visible descendant.
        b[1] = True
        f["surfaces"][b[3]][1:3] = ["visible", True]
        self.assert_reading(f)
        box = f["boxes"][b[3]]
        box[2:] = f["boxes"][a[3]][2:]
        f["signals"]["details"][b[3]][9] = geometry(box, probes=[False]*4)
        self.assert_reading(f, conflict=True)  # A missed B's centre.
        f["selected"] += "bc"
        self.assert_reading(f)  # B and C can both be outside A.

    def test_exact_hits_form_a_chain_only_within_one_sample(self):
        s, frames = controlled_stream(48)
        f = frames["release-2"]
        shared_read(s, f, "same-miss")
        self.assert_reading(f)  # Overlapping control, all its queries missed.
        d = f["signals"]
        d["details"][2][9][2][0] = True
        self.assert_reading(f, conflict=True)
        # In document order the first node can contain a second, even
        # with the same caption or no extra occurrence of that caption.
        first = d["members"][0][2]
        for part, valid in ((first, True), (first[2:5], True), ("", True),
                            ("outside"+first, False), (first+"!", False)):
            d["members"][1][2] = f["fullChoices"][1] = f["choices"][1] = part
            f["selected"] = first if valid else first+" "+part
            self.assert_reading(f, conflict=not valid)
        d["members"][1][2] = f["fullChoices"][1] = f["choices"][1] = first
        f["selected"] = first
        f["surfaces"][2][2] = True
        d["details"][1][9][2][0] = False
        self.assert_reading(f, conflict=True)  # A different shared point proves nesting.
        d["details"][1][9][2][0] = True
        d["details"][1][9][1] = [["clip", "0", "0", 320, 500, "hidden", "hidden", None]]
        self.assert_reading(f, conflict=True)  # The second box cannot skip an ancestor clip.
        d["details"][2][9][1] = deepcopy(d["details"][1][9][1])
        self.assert_reading(f)
        self.assert_reading(frames["settled"])  # Earlier nesting is not a new requirement.

    def test_text_fragments_can_nest_or_use_later_disjoint_occurrences(self):
        for whole, parts, possible in (
                ("a"*30+"bcd", ["a"]*30+["bc", "cd"], False),
                ("x"*30+"abab", ["x"]*30+["aba", "b", "ab"], False),
                ("x"*30+"abaab", ["x"]*30+["aba", "b", "ab"], True),
                ("abcde", ["ab", "bc", "de"], False),
                ("abcde", ["abcd", "bc", "de"], False),
                ("abcde", ["abcde", "abc", "bc", "de"], True),
                ("abcdbcde", ["abcd", "bc", "bcde"], True),
                ("abcde", ["bc", "bcd"], False),
                ("xyxyx", ["xyx", "yx", "xyx"], False),
                ("xyxyxyx", ["xyx", "yx", "xyx"], True),
                ("abc", ["abc", "abc", "", "bc"], True),
                ("ab  cd", ["ab", "cd"], True),
                ("ab  cd", ["ab cd"], False),
                ("ab\t\ncd", ["ab\t\ncd"], True),
                ("a\u00a0b", ["a b"], False),
                ("ab", ["a", "b"], True),
                ("a\u0085b", ["\u0085"], True),
                ("a\ufeffb", ["\ufeff"], False)):
            with self.subTest(whole=whole, parts=parts):
                s, frames = controlled_stream(48)
                f = frames["issued"]
                for part in parts:
                    member(s, f, 1, 3, hidden=True)
                    f["signals"]["members"][-1][2] = f["fullChoices"][-1] = part
                f["selected"] = whole
                self.assert_reading(f, conflict=not possible)

    def test_shared_hit_reconciles_different_queries_without_using_append_order(self):
        s = Stream(213)
        f = s.row("view")["state"]
        departments(s, f, (1, 2))
        d = f["signals"]
        # The old fixture put two unrelated department rows at this point.
        second = f["boxes"][1]
        second[2:] = f["boxes"][0][2:]
        d["details"][1][9] = geometry(second, 1)
        self.assert_reading(f, conflict=True)
        second[3] += 32
        d["details"][1][9] = geometry(second, 1)
        self.assert_reading(f)
        # The external alert is appended after the named controls, but
        # could be either above or below the first row in the actual tree.
        label = f["options"][0]
        alert = hint_node(f, "outside", label, role="alert")
        f["boxes"][2][2:] = f["boxes"][0][2:]
        d["details"][2][9] = geometry(f["boxes"][2])
        for text, conflict in ((label, False), ("outer "+label, False), (label[1:5], False), ("other", True)):
            alert[2] = text
            hint_queries(f, alerts=[alert])
            self.assert_reading(f, conflict=conflict)
        f["surfaces"][2][2] = False
        d["details"][2][9][2] = [False]*4
        self.assert_reading(f)

    def test_one_hit_binds_the_intervening_subtree_and_its_text_positions(self):
        f = Stream(213).row("view")["state"]
        outer, part, last = [hint_node(f, ui.PICKER+"note", word, role="alert")
                             for word in ("abcdef", "abcd", "cdef")]
        f["boxes"][2][2:] = f["boxes"][0][2:]
        f["signals"]["details"][2][9] = geometry(f["boxes"][2])
        for word, conflict in (("absent", True), ("abcd", True), ("ab", False), ("def", True),
                               ("cdef", False), ("", False)):
            part[2] = word
            hint_queries(f, alerts=[outer, part, last])
            self.assert_reading(f, conflict=conflict)
        # Insertion of an independent occurrence makes the order possible.
        outer[2], part[2] = "abcdefcdef", "abcd"
        hint_queries(f, alerts=[outer, part, last])
        self.assert_reading(f)

    def test_selection_shares_text_but_has_no_fixed_order_relative_to_members(self):
        s, frames = controlled_stream(48)
        f = frames["issued"]
        member(s, f, 1, 3, hidden=True)
        d = f["signals"]
        d["members"][0][2] = f["fullChoices"][0] = "abcd"
        d["panel"]["selection"] = "cdef"
        for whole, conflict in (("abcdef", True), ("cdefabcd", False), ("abcdefcdef", False)):
            f["selected"] = whole
            self.assert_reading(f, conflict=conflict)
        d["panel"]["selection"] = "bc"
        f["selected"] = "abcd"
        self.assert_reading(f)

    def test_inferred_ancestors_keep_hits_from_other_points_in_the_same_read(self):
        f = Stream(213).row("view")["state"]
        notes = []
        for corner, size, word in ((10, 80, "above inside"), (15, 60, "inside"), (55, 20, "inside")):
            row = hint_node(f, "extra", word, role="alert")
            notes.append(row)
            f["boxes"][-1][2:] = [corner, corner, size, size]
            f["signals"]["details"][-1][9] = geometry(f["boxes"][-1])
        hint_queries(f, alerts=notes)
        self.assert_reading(f)
        # The first two hit at (30,30) and the last two at (60,60).
        # The middle box did not sample (70,70), but the outermost
        # cannot miss there when the innermost recorded a hit.
        f["signals"]["details"][0][9][2][3] = False
        self.assert_reading(f, conflict=True)
        f["signals"]["details"][2][9][2][3] = False
        self.assert_reading(f)

    def test_wheel_hit_identifies_the_scroller_scope_not_a_specific_row(self):
        s, _ = inspection_stream(48)
        f = next(e["state"] for e in s.rows if e["event"] == "panel" and e["operation"] == "open")
        d = f["signals"]
        alert = hint_node(f, "outer", d["members"][0][2], role="alert")
        box = f["boxes"][alert[3]]
        box[2:] = [99, 119, 2, 2]  # wheel centre, distinct from the two row centres
        d["details"][-1][9] = geometry(box)
        hint_queries(f, alerts=[alert])
        self.assert_reading(f, conflict=True)  # Without the port it must contain both rows.
        alert[2] = f["selected"]
        hint_queries(f, alerts=[alert])
        self.assert_reading(f)
        d["details"][-1][9] = geometry(box, clips=[d["panel"]["port"]])
        alert[2] = d["members"][0][2]
        hint_queries(f, alerts=[alert])
        self.assert_reading(f)

    def test_next_element_follows_the_whole_subtree_in_this_read_only(self):
        s, frames = controlled_stream(48)
        f = frames["release-2"]
        d = f["signals"]
        for row in ([ui.APPROVER+"select", True, f["selected"], 0], *d["members"]):
            with self.subTest(slot=row[3]):
                hint_queries(f, following=row)
                self.assert_reading(f, conflict=True)
        first = d["members"][0]
        # Same caption and rectangle do not give a second box the first one's identity.
        sibling = hint_node(f, ui.PICKER+"extra", first[2])
        f["boxes"][-1][2:] = f["boxes"][1][2:]
        f["surfaces"][-1][2] = False
        d["details"][-1][9] = geometry(f["boxes"][-1], probes=[False]*4)
        hint_queries(f, following=sibling)
        self.assert_reading(f)
        f["surfaces"][-1][2] = True
        self.assert_reading(f, conflict=True)  # Sibling and popup row cannot both contain the hit element.
        f["surfaces"][-1][2] = False
        d["details"][-1][9][2][0] = True
        self.assert_reading(f, conflict=True)
        d["details"][-1][9][2][0] = False
        member(s, f, 1, 3)
        self.assert_reading(f, conflict=True)  # A named child follows the immediate sibling.
        # The same slot number is free to identify another node in another read.
        hint_queries(frames["issued"], following=hint_node(frames["issued"], ui.PICKER+"peer", first[2]))
        self.assert_reading(frames["issued"])

    def test_related_hits_need_an_exact_point_and_known_ancestry(self):
        s = Stream(25)
        f = member_frame(s, s.row("view")["state"])
        self.assertEqual(f["boxes"][0][2:], f["boxes"][1][2:])
        self.assert_reading(f)  # A row hit is also a hit inside the wrapper.
        f["surfaces"][0][2] = False
        self.assert_reading(f, conflict=True)
        f["signals"]["details"][0][9][3][0] = "8.125"
        self.assert_reading(f)  # Same rounded box but two different centres.
        f["signals"]["details"][0][9][3][0] = "8"
        f["surfaces"][1][2] = False
        self.assert_reading(f)  # No centre hit required.
        f["signals"]["details"][0][9][2][2] = False
        self.assert_reading(f, conflict=True)
        f["signals"]["details"][1][9][2][2] = False
        self.assert_reading(f)

    def test_passive_sample_parent_conflict_cannot_be_repaired_by_the_next_read(self):
        s, frames = controlled_stream(14, waiting=False)
        f = frames["issued"]
        sub = deepcopy(f)
        sub["signals"]["watch"] = None
        member_frame(s, sub)
        slot = f["signals"]["watch"]
        slot["changes"] = [dict(ordinal=1, at=slot["at"], cause="mutation", removed=[], state=sub)]
        for view in frames.values():
            watch = view["signals"]["watch"]
            if watch and watch["slot"] >= slot["slot"]:
                watch["cursor"] = 1
                if watch["cut"]:
                    watch["cut"][1] = 1
        driver = SimpleNamespace(api=SimpleNamespace(check=lambda value: require(value, "stopped")))
        prefix = [dict(event="state", state=f)]
        for conflict in (False, True):
            if conflict:
                hint_queries(sub, following=sub["signals"]["members"][0])
            s.reanchor()
            for operation in (lambda: ui.Session.check_frame(driver, f),
                              lambda: observations.input_documents(prefix, {}, s.p, incomplete=True),
                              lambda: read(s)):
                if conflict:
                    with self.assertRaisesRegex(Blocked, "stopped|conflicting-directory-tree"):
                        operation()
                else:
                    operation()

    def test_unboxed_sibling_needs_a_possible_distinct_occurrence_after_the_popup(self):
        s, frames = controlled_stream(48)
        f = frames["settled"]
        d = f["signals"]
        for _ in range(2):
            member(s, f, 1, 3, hidden=True)
            hidden = d["members"][-1]
            hint_queries(f, following=hidden)
            self.assert_reading(f, conflict=True)
        d["panel"]["rows"][-1] = False
        self.assert_reading(f)
        hint_queries(f, alerts=[hidden], following=hidden)
        self.assert_reading(f)
        hint_queries(f, alerts=[hidden, hidden], following=hidden)
        self.assert_reading(f, conflict=True)
        hint_queries(f, alerts=[hidden, hidden], adjacent=0)
        self.assert_reading(f, conflict=True)  # Only one match after the popup.
        d["candidate_alert"] = 1
        self.assert_reading(f)
        f = frames["issued"]
        member(s, f, 1, 3, hidden=True)
        f["signals"]["panel"]["rows"][-1] = False
        hint_queries(f, following=f["signals"]["members"][0])
        f.update(focused=hidden[0], focused_tag="LI")
        f["signals"]["panel"]["focus"] = "other"
        self.assert_reading(f)
        f["signals"]["panel"]["focus"] = "inside"
        self.assert_reading(f, conflict=True)
        # A counted control can have two nodes with the same test id and text.
        row = [ui.SECTION, False, "same", None]
        f["signals"]["panel"]["focus"] = "body"
        f.update(focused=None, focused_tag="BODY", section=2)
        hint_queries(f, alerts=[row], following=row)
        self.assert_reading(f)
        f["section"] = 1
        self.assert_reading(f, conflict=True)

    def test_next_alert_and_first_diagnostic_resolve_elements_not_names(self):
        s, frames = controlled_stream(48)
        f = frames["issued"]
        key = "quota-reset-unmatched-representatives"
        first = hint_node(f, key, "one", role="alert")
        second = hint_node(f, key, "two", role="alert")
        f["selected"] = "one"
        hint_queries(f, alerts=[first, second], diagnostic=first, adjacent=1)
        self.assert_reading(f)  # Only the first matching diagnostic is excluded.
        f["surfaces"][2][1:3] = ["hidden", False]
        f["signals"]["details"][2][9][2] = [False]*4
        second[1] = f["signals"]["alerts"][1][1] = False
        self.assert_reading(f)  # Distinct nodes need not share styles.
        f["selected"] = ""
        self.assert_reading(f, conflict=True)  # The intervening node is a child.
        f["selected"] = "one"
        f["signals"]["candidate_alert"] = 0
        self.assert_reading(f, conflict=True)
        hint_queries(f, alerts=[first, second], diagnostic=second)
        self.assert_reading(f, conflict=True)
        hint_queries(f, messages=[(first, "DIV", False)], alerts=[first, second], diagnostic=first)
        self.assert_reading(f)  # One box in three different queries.
        f = frames["settled"]
        m = f["signals"]["members"][0]
        f["signals"]["details"][m[3]][1] = "alert"
        outer = hint_node(f, "external", "same", role="alert")
        hint_queries(f, alerts=[m, outer], adjacent=1)
        self.assert_reading(f)
        hint_queries(f, alerts=[outer, m], adjacent=0)
        self.assert_reading(f, conflict=True)

    def test_combined_selector_orders_must_be_acyclic(self):
        f = Stream(213).row("view")["state"]
        x = hint_node(f, ui.PICKER+"a", "same", role="alert")
        y = hint_node(f, ui.PICKER+"b", "same", role="status")
        z = hint_node(f, "extra", "same", role="alert")
        messages = [(y, "DIV", False), (z, "DIV", False)]
        hint_queries(f, messages=messages, alerts=[x, z])
        self.assert_reading(f)
        hint_queries(f, messages=messages, alerts=[z, x])  # named x < y, menu y < z, alerts z < x
        self.assert_reading(f, conflict=True)
        # An appended hint can precede a named element in document order.
        hint_queries(f, messages=messages[::-1], alerts=[x, z])
        self.assert_reading(f)
        f = Stream(213).row("view")["state"]
        for n in range(2):
            f["signals"]["options"].append([ui.PICKER+"option-"+str(n), False, "same"])
        a, b = [r+[None] for r in f["signals"]["options"]]
        hint_queries(f, alerts=[a, b], messages=[(a, "P", False), (b, "P", False)])
        self.assert_reading(f)
        hint_queries(f, alerts=[a, b], messages=[(b, "P", False), (a, "P", False)])
        self.assert_reading(f, conflict=True)

    def test_siblings_share_parent_and_menu_scope_even_when_one_is_an_alert(self):
        _, frames = controlled_stream(48)
        f = frames["issued"]
        d = f["signals"]
        d.update(list=[0, 0, 320, 320, 255, 600, "listbox"], list_owner=[ui.PICKER+"menu", "DIV"])
        scroll = ["list", "0", "0", 320, 255, "hidden", "auto", [0, 0, 320, 600]]
        clip = ["clip", "0", "0", 320, 500, "hidden", "hidden", None]
        d["details"][0][9][1] = [scroll]
        wrapper = [ui.APPROVER+"select", True, f["selected"], 0]
        alert = hint_node(f, ui.PICKER+"extra", "text", role="alert", clips=[scroll])
        messages = [(wrapper, "DIV", True), (alert, "P", True)]
        hint_queries(f, messages=messages, alerts=[alert], adjacent=0)
        tree = [("menu", None), ("list", "menu"), (0, "list"), ("popup", 0), (1, "list")]
        list_tree(f, tree)
        self.assert_reading(f)
        d["message_nodes"][1][1] = False
        self.assert_reading(f, conflict=True)
        d["message_nodes"][0][1] = False
        list_tree(f, tree, gaps=(0, 1))
        self.assert_reading(f)
        d["details"][1][9][1].insert(0, clip)
        self.assert_reading(f, conflict=True)
        d["details"][1][9][1].pop(0)
        for keep in (messages[:1], messages[1:]):
            hint_queries(f, messages=keep, alerts=[alert], adjacent=0)
            list_tree(f, tree)
            self.assert_reading(f, conflict=True)
        hint_queries(f, messages=messages, alerts=[alert], adjacent=0)
        list_tree(f, tree)
        d["messages"][0][2] = "unknown"
        self.assert_reading(f, conflict=True)

    def test_menu_contains_the_bound_popup_and_both_sibling_queries(self):
        _, frames = controlled_stream(48)
        f = frames["issued"]
        d = f["signals"]
        wrapper = [ui.APPROVER+"select", True, f["selected"], 0]
        alert = hint_node(f, ui.PICKER+"extra", "text", role="alert")
        messages = [(wrapper, "DIV", False), (alert, "P", False)]
        hint_queries(f, messages=messages, alerts=[alert], adjacent=0)
        self.assert_reading(f, conflict=True)  # An owned listbox must be found inside this menu.
        d["panel"]["owned"] = False
        self.assert_reading(f)
        hint_queries(f, messages=messages[1:], alerts=[alert], adjacent=0)
        self.assert_reading(f, conflict=True)
        d.update(list=[0, 0, 320, 320, 255, 600, "listbox"], list_owner=[ui.PICKER+"menu", "DIV"])
        scroll = ["list", "0", "0", 320, 255, "hidden", "auto", [0, 0, 320, 600]]
        for detail in d["details"]:
            detail[9][1] = [scroll]
        for key, kind in ((ui.PICKER+"empty", "empty"), (None, "loading")):
            with self.subTest(kind=kind):
                for items in (f["boxes"], f["surfaces"], d["details"]):
                    items[-1][0] = key or "notice-1"
                d["details"][-1][1] = None
                following = [key, True, "text", 1]
                hint_queries(f, messages=[(wrapper, "DIV", True), (following, "P", True)], following=following)
                d.update(loading=[], empty=[])
                d[kind] = [1]
                list_tree(f, [("menu", None), ("list", "menu"), (0, "list"), (1, "list")])
                self.assert_reading(f)
                d["message_nodes"][0][1] = False
                self.assert_reading(f, conflict=True)

    def test_nested_members_cannot_be_siblings_or_borrow_department_scroll(self):
        _, frames = controlled_stream(48)
        f = frames["settled"]
        d = f["signals"]
        d.update(list=[0, 0, 320, 320, 255, 600, "listbox"], list_owner=[ui.PICKER+"menu", "DIV"])
        scroll = ["list", "0", "0", 320, 255, "hidden", "auto", [0, 0, 320, 600]]
        for detail in d["details"]:
            detail[9][1] = [scroll]
        wrapper = [ui.APPROVER+"select", True, f["selected"], 0]
        row = d["members"][0]
        d["details"][1][1] = "status"
        hint_queries(f, messages=[(wrapper, "DIV", True), (row, "DIV", False)])
        tree = [("menu", None), ("list", "menu"), (0, "list"), ("popup", 0), (1, "popup"), (2, "popup")]
        list_tree(f, tree)
        self.assert_reading(f)
        d["message_nodes"][1][1] = True
        self.assert_reading(f, conflict=True)
        hint_queries(f, messages=[(wrapper, "DIV", True)])
        list_tree(f, tree)
        self.assert_reading(f, conflict=True)
        d["details"][1][1] = "option"  # Excluded by the menu selector.
        self.assert_reading(f)
        f["boxes"][1][3] = 300
        f["surfaces"][1][2] = False
        d["details"][1][9] = geometry(f["boxes"][1], clips=[scroll], probes=[])
        self.assert_reading(f)
        self.assertEqual(observations.layout(f)[1][1:], (False, False, False))
        d["details"][0][9][1] = []
        self.assert_reading(f, conflict=True)

    def test_clip_suffixes_and_subtree_intervals_require_the_same_ancestor(self):
        _, frames = controlled_stream(48)
        f = frames["release-2"]
        d = f["signals"]
        outer = ["clip", "0", "0", 320, 500, "hidden", "hidden", None]
        inner = ["clip", "1", "1", 318, 460, "hidden", "hidden", None]
        d["details"][0][9][1] = [outer]
        for detail in d["details"][1:]:
            detail[9][1] = [inner, outer]
        self.assert_reading(f)
        d["details"][2][9][1].pop()
        self.assert_reading(f, conflict=True)
        port = ["panel", "0", "0", 320, 255, "hidden", "auto", [0, 0, 320, 600]]
        d["panel"]["port"] = port
        for detail in d["details"][1:]:
            detail[9][1] = [port, outer]
        self.assert_reading(f)
        d["details"][0][9][1] = [port, outer]
        self.assert_reading(f, conflict=True)
        d["details"][0][9][1] = [outer]
        peer = hint_node(f, "extra", "external", clips=[port, outer])
        hint_queries(f, following=peer)
        self.assert_reading(f, conflict=True)

        f = Stream(213).row("view")["state"]
        f["signals"].update(list=[0, 0, 320, 320, 255, 600, "listbox"], list_owner=[ui.PICKER+"menu", "DIV"])
        scroll = ["list", "0", "0", 320, 255, "hidden", "auto", [0, 0, 320, 600]]
        rows = [hint_node(f, ui.PICKER+k, k, clips=[scroll, outer]) for k in ("first", "middle", "last")]
        hint_queries(f, messages=[(r, "DIV", i != 1) for i, r in enumerate(rows)])
        list_tree(f, [("menu", None), ("list", "menu"), (0, "list"), (1, "list"), (2, "list")], gaps=(1,))
        chain = f["signals"]["details"][1][9][1]
        chain.insert(0, inner)
        self.assert_reading(f)  # A nested display between two direct children.
        same = deepcopy(f)
        same["boxes"][2][2:] = same["boxes"][0][2:]
        same["signals"]["details"][2][9][3] = same["signals"]["details"][0][9][3]
        self.assert_reading(same, conflict=True)
        same["surfaces"][2][2] = False
        same["signals"]["details"][2][9][2] = [False]*4
        self.assert_reading(same)
        chain.pop()
        self.assert_reading(f, conflict=True)
        chain.clear()
        self.assert_reading(f, conflict=True)

    def test_combobox_wrapper_and_input_only_share_their_actual_sources(self):
        s, frames = controlled_stream(48)
        frame = frames["issued"]
        panel_data = frame["signals"]["panel"]
        panel_data.update(id=None, owned=False, expanded=None, filter=None)
        self.assert_reading(frame)  # No unique input, but a wrapper with empty text.
        for key, value in (("id", "popup"), ("expanded", "false")):
            panel_data[key] = value
            self.assert_reading(frame, conflict=True)
            panel_data[key] = None
        panel_data.update(filter="", id=None, expanded="true")
        frame["signals"]["details"][0][4] = "false"  # wrapper attribute, not the input
        self.assert_reading(frame)
        panel_data["id"] = ""  # aria-controls || null
        self.assert_reading(frame, conflict=True)
        panel_data.update(id="popup", filter="typed", selection="caption")
        self.assert_reading(frame, conflict=True)
        frame["selected"] = "prefix caption suffix"
        self.assert_reading(frame)
        frame["selected"] = None
        self.assert_reading(frame, conflict=True)
        # The popup id is a DOM id, not the selected member's test id.
        f = frames["settled"]
        f["signals"]["panel"].update(id="other-panel", expanded="false")
        self.assert_reading(f)
        f["selected"] = " ".join(reversed(f["fullChoices"]))
        self.assert_reading(f, conflict=True)
        f["selected"] = f["fullChoices"][0]
        self.assert_reading(f, conflict=True)
        f["choices"][1] = f["fullChoices"][1] = f["signals"]["members"][1][2] = f["selected"][:4]
        self.assert_reading(f)  # A nested descendant can share the parent's text.
        absent = Stream(213).row("view")["state"]
        self.assert_reading(absent)
        absent["selected"] = ""
        self.assert_reading(absent, conflict=True)

    def test_selection_filters_elements_in_order_including_unboxed_duplicates(self):
        s, frames = controlled_stream(48)
        f = frames["settled"]
        data = f["signals"]
        for person in (3, 1, 3):
            member(s, f, 1, person, hidden=True)
        a, b, c = [row[0] for row in data["members"][:3]]
        # The second boxed member is selected but styled hidden. A later
        # namesake of the first one is unboxed and can be selected instead.
        f["surfaces"][2][1:] = ["hidden", False, "true"]
        data["members"][1][1] = False
        for names, possible in (([b], True), ([b, a], True), ([b, c, a, c], True), ([b, c, c], True),
                                ([b, c, c, c], False), ([b, c, c, a], False), ([a, b], False),
                                ([b, b], False), ([c, a], False), ([b, a+"0"], False)):
            with self.subTest(names=names):
                data["panel"]["selected"] = names
                self.assert_reading(f, conflict=not possible)
        # Giving the first occurrence the same name as a later required
        # one does not make a greedy match to the optional one conclusive.
        hidden = data["members"].pop()
        hidden[0] = a
        data["members"].insert(0, hidden)
        f["fullChoices"].insert(0, f["fullChoices"].pop())
        f["selected"] = " ".join(f["fullChoices"])
        f["surfaces"][1][3] = "true"
        data["panel"]["selected"] = [a, b]
        self.assert_reading(f)
        data["panel"]["selected"] = [a, a, b]
        self.assert_reading(f)
        data["panel"]["selected"] = [b, a]
        self.assert_reading(f, conflict=True)

    def test_selection_keeps_full_raw_names_beyond_the_boxed_text_limit(self):
        s, frames = controlled_stream(48)
        f = frames["settled"]
        d = f["signals"]
        for n in range(25):
            member(s, f, 1, 3)
            box = f["boxes"][-1]
            box[3], box[5] = 185+25*n, 20
            d["details"][-1][9] = geometry(box)
        del f["choices"][25:]
        raw_name = ui.APPROVER+"option-raw"
        for lines in (f["boxes"], f["surfaces"], d["details"], d["members"]):
            lines[-1][0] = raw_name
        f["surfaces"][-1][3] = "true"
        d["panel"]["selected"] = [raw_name]
        self.assert_reading(f)
        # Another unknown test id cannot substitute for this element,
        # even though both project to the same business symbol.
        d["panel"]["selected"] = [ui.APPROVER+"option-other"]
        self.assert_reading(f, conflict=True)
        d["panel"]["selected"] = [raw_name]
        f["fullChoices"].pop()
        self.assert_reading(f, conflict=True)

    def test_one_popup_is_a_subtree_of_the_complete_member_query(self):
        s, frames = controlled_stream(48)
        f = frames["settled"]
        d = f["signals"]
        for _ in range(2):
            member(s, f, 1, 3, hidden=True)
        flags = d["panel"]["rows"]
        flags[-1] = False  # An unboxed namesake in a second popup is possible.
        self.assert_reading(f)
        flags[-2:] = [False, True]
        self.assert_reading(f, conflict=True)
        flags[-2:] = [True, True]
        for rows in (f["boxes"], f["surfaces"], d["details"]):
            rows.append(rows.pop(0))
        for row in d["members"]:
            if row[3] is not None:
                row[3] -= 1
        self.assert_reading(f, conflict=True)  # A shown ancestor cannot follow its descendants.

    def test_reading_binds_ordered_texts_geometry_and_control_projections(self):
        s = Stream(213)
        f = s.row("view")["state"]
        d = f["signals"]
        d["options"].extend([[ui.PICKER+"all", False, "All"], [ui.PICKER+"option-blank", False, ""]])
        departments(s, f, range(1, 28))
        del f["options"][25:]
        f["surfaces"][0][1:3] = ["hidden", False]
        d["options"][2][1] = False
        d["active"] = d["options"][-1][0]
        f.update(pager="", disabled=False)
        self.assert_reading(f)
        for array, index, wrong in ((f["options"], 0, f["options"][1]), (d["details"][0][9], 0, 1),
                                    (d["options"][1], 1, True), (f["surfaces"][0], 1, "visible"),
                                    (f, "pager", None), (f, "entry", -1), (f, "section", -1)):
            with self.subTest(index=index, wrong=wrong):
                old, array[index] = array[index], wrong
                self.assert_reading(f, conflict=True)
                array[index] = old
        f["disabled"] = None  # A pager can exist without a next button.
        self.assert_reading(f)
        for name, key, value in ((ui.TRIGGER+"-label", "label", ""), (ui.PICKER+"error", "errorText", ""),
                                 (ui.PICKER+"pagination", "pager", ""), ("next", "disabled", False),
                                 (ui.SAVE, "save", False), ("quota-reset-department-select", "entry", 1)):
            with self.subTest(name=name):
                f = Stream(213).row("view")["state"]
                f.update(pager="")
                box = [name, False, 1, 2, 3, 4]
                f.update(boxes=[box], surfaces=[[name, "visible", True, None]])
                f["signals"]["details"] = [[name, None, None, None, None, 3, 3, 4, 4, geometry(box)]]
                f[key] = value
                self.assert_reading(f)
                f[key] = 0 if key == "entry" else None
                self.assert_reading(f, conflict=True)

    def test_notices_share_slots_across_queries_but_not_within_one_selector(self):
        f = Stream(213).row("view")["state"]
        d = f["signals"]
        d.update(messages=[[None, True, "A"]], message_nodes=[["DIV", False]], alerts=[[None, True, "A"]])
        f.update(errors=["A"])
        notice(f, role="alert")
        d["hints"].append(0)
        self.assert_reading(f)
        d["details"][0][1] = None
        self.assert_reading(f, conflict=True)
        d["details"][0][1] = "alert"
        d["alerts"][0][2] = f["errors"][0] = "B"
        self.assert_reading(f, conflict=True)
        d["alerts"][0][2] = f["errors"][0] = "A"
        d["alerts"].append([None, True, "A"])
        d["hints"].append(0)
        f["errors"].append("A")
        self.assert_reading(f, conflict=True)
        d["hints"].pop()
        notice(f, role="alert")
        # Both alert boxes used to claim the same hit. That would put
        # the second alert inside the menu, where it isn't recorded.
        self.assert_reading(f, conflict=True)
        f["boxes"][1][3] += 25
        d["details"][1][9] = geometry(f["boxes"][1])
        self.assert_reading(f)
        d["messages"].append([None, True, "A"])
        d["message_nodes"].append(["DIV", False])
        d["hints"] = [0, 1, 0, 1]
        for lines in (f["boxes"], f["surfaces"], d["details"]):
            lines[1][0] = "notice-1"
        self.assert_reading(f)
        d["hints"] = [0, 1, 1, 0]
        self.assert_reading(f, conflict=True)
        f = Stream(213).row("view")["state"]
        loading_frame(f)
        self.assert_reading(f)
        f["signals"]["details"][0][9][1] = []
        self.assert_reading(f, conflict=True)
        f["signals"]["messages"][0][1] = False
        f["signals"]["hints"][0] = None
        f["boxes"], f["surfaces"], f["signals"]["details"] = [], [], []
        list_page(f)
        self.assert_reading(f)
        f["signals"]["list"] = f["signals"]["list_owner"] = None
        self.assert_reading(f, conflict=True)

    def test_scroll_sources_and_alert_ownership_are_local_to_one_sample(self):
        s, _ = inspection_stream(48)
        for row in (r for r in s.rows if r["event"] == "panel" and r["operation"] != "close"):
            f = row["state"]
            self.assert_reading(f)
            port = f["signals"]["panel"]["port"]
            port[7][1] = 40-port[7][1]
            self.assert_reading(f, conflict=True)
            port[7][1] = 40-port[7][1]
            port[6] = "hidden"
            for line in f["signals"]["details"][1:]:
                line[9][1][0][6] = "hidden"
            self.assert_reading(f, conflict=True)
        f = Stream(213).row("view")["state"]
        loading_frame(f)
        self.assert_reading(f)
        f["signals"]["list"][1] += 1
        self.assert_reading(f, conflict=True)
        f = Stream(213).row("view")["state"]
        d = f["signals"]
        d.update(diagnostic=["quota-reset-unmatched-representatives", False, ""], hints=[None])
        f["diagnostics"] = ""
        self.assert_reading(f)
        d["diagnostic"][0] = ui.PICKER+"error"
        self.assert_reading(f, conflict=True)
        d.update(diagnostic=None, following=[None, False, ""])
        f["diagnostics"] = None
        self.assert_reading(f, conflict=True)

    def test_hints_reference_the_matching_full_query_and_raw_text(self):
        for kind in ("department", "candidate"):
            s = Stream(213)
            f = s.row("view")["state"]
            d = f["signals"]
            if kind == "department":
                departments(s, f, [1])
                name, shown, text = d["options"][0]
                slot = 0
            else:
                member_frame(s, f)
                name, shown, text, slot = d["members"][0]
            d["details"][slot][1] = "alert"
            d.update(alerts=[[name, shown, text]], hints=[slot])
            f["errors"] = [text]
            self.assert_reading(f)
            d["alerts"][0][2] = f["errors"][0] = "same box, other text"
            self.assert_reading(f, conflict=True)
            f = Stream(213).row("view")["state"]
            d = f["signals"]
            d.update(alerts=[[name, False, text]], hints=[None])
            self.assert_reading(f, conflict=True)
            if kind == "department":
                d["options"] = [[name, False, text]]
            else:
                d["members"] = [[name, False, text, None]]
                f["fullChoices"] = [text]
            self.assert_reading(f)
            d["alerts"] *= 2
            d["hints"] *= 2
            self.assert_reading(f, conflict=True)

    def test_held_wait_disappearance_is_not_an_absent_or_deferred_indicator(self):
        for n in (14, 16, 18, 20):
            for route in ("window", "direct"):
                compare = self.comparison(n, browse_packet(definition(n), route))
                for initial, final, effect, outcome in (
                        (False, False, "unproven", None), (True, False, "withdrawn", False),
                        (False, True, "late", None), (True, True, "retained", True)):
                    with self.subTest(n=n, route=route, effect=effect):
                        s, frames = controlled_stream(n, waiting=False)
                        if initial:
                            loading_frame(frames["issued"])
                        if final:
                            loading_frame(frames["release-0"])
                        proof = compare(s)
                        self.assertIs(proof["matched"], outcome is True)
                        self.assertIs(proof["checks"]["window/obsolete.unaffected"], outcome)
                        self.assertEqual(proof["recorded"]["window/obsolete.waiting"], effect)
                        self.assertEqual("window/obsolete.unaffected" in proof["unproven"], outcome is None)
                        self.assertEqual(proof["recorded"]["window/obsolete.effect"] == "regressed",
                                         effect == "withdrawn")

    def test_wait_loss_inside_a_drained_batch_survives_restoration_and_respects_cut(self):
        compare = self.comparison(14)
        for point, before, expected in (("release-1", True, False), ("release-1", False, True),
                                        ("release-0", False, False)):
            with self.subTest(point=point, before=before):
                s, frames = controlled_stream(14)
                slot = frames[point]["signals"]["watch"]
                batch = deepcopy(frames["view:issue-1"])
                batch["signals"]["watch"] = None
                slot["changes"] = [dict(ordinal=1, at=slot["at"], cause="mutation", removed=[], state=batch)]
                for f in frames.values():
                    watch = f["signals"]["watch"]
                    if watch and watch["slot"] >= slot["slot"]:
                        watch["cursor"] = 1
                        if watch["cut"] and (before or watch is not slot):
                            watch["cut"][1] = 1
                verdict = compare(s)
                self.assertIs(verdict["checks"]["window/obsolete.unaffected"], expected)
                self.assertIs(verdict["matched"], expected)
                self.assertEqual(verdict["recorded"]["window/obsolete.waiting"],
                                 "retained" if expected else "withdrawn")

    def test_error_ownership_is_not_appearance_or_delivery_order(self):
        for n, points, point, effect, origin, consistent in (
                (32, [1], 1, "appeared", "current", True),
                (38, [0, 1], 0, "appeared", "conflict", False),
                (38, [1], 1, "appeared", "unproven", True),
                (47, [1, 0], 1, "appeared", "current", True),
                (47, [1, 0], 0, "retained", "unproven", True),
                (47, [0], 0, "appeared", "unproven", None),
                (47, [1], 0, "withdrawn", "absent", False),
                (74, [0, 2], 0, "appeared", "conflict", False),
                (209, [2, 1, 0], 0, "retained", "unproven", True)):
            with self.subTest(n=n, points=points, point=point):
                compare = self.comparison(n)
                with patch("test_delivery_isolated_observations.fixture_reply", controlled_reply):
                    s = Stream(n)
                failure_frames(s, *("release-"+str(i) for i in points), "settled", "view:deliver")
                verdict = compare(s)
                self.assertEqual(verdict["recorded"][f"error/release-{point}.origin"], origin)
                self.assertEqual(verdict["recorded"][f"error/release-{point}.effect"], effect)
                self.assertIs(verdict["checks"]["window/candidate-error.consistent"], consistent)
                self.assertIs(verdict["matched"], consistent is True)

    def test_ambiguous_writer_cannot_satisfy_a_prebound_origin_or_be_invented_from_a_get(self):
        for n in (32, 38):
            d = definition(n)
            spec = controlled_packet(d)
            relation = "error/release-1.origin"
            spec["record_only"]["relations"].remove(relation)
            spec["checks"][relation] = "current"
            compare = self.comparison(n, spec)
            for kind in (Stream, RecheckingStream):
                with self.subTest(n=n, kind=kind), patch("test_delivery_isolated_observations.fixture_reply", controlled_reply):
                    s = kind(n)
                    frames = failure_frames(s, "release-1", "settled", "view:deliver")
                    proof = compare(s)
                    self.assertEqual(relation in proof["unproven"], n == 38)
                    self.assertEqual(proof["matched"], n == 32)
                    self.assertEqual(proof["recorded"]["generation/2.source-reads"], int(kind is RecheckingStream))
                    frames["release-1"]["signals"]["candidate_alert"] = None
                    detached = compare(s)
                    self.assertIn(relation, detached["unproven"])
                    self.assertIn("window/candidate-error.consistent", detached["unproven"])
                    frames["release-1"]["signals"]["candidate_alert"] = 1
                    with self.assertRaisesRegex(Blocked, "conflicting-directory-alert"):
                        compare(s)
                    frames["release-1"]["signals"]["candidate_alert"] = 0
                    frames["release-1"]["errors"].clear()
                    with self.assertRaisesRegex(Blocked, "conflicting-directory-alert"):
                        compare(s)
            spec["checks"][relation] = "unproven"
            with self.assertRaises(Blocked):
                business.expectation(definition=d, predicates=spec)

    def test_unrelated_or_unrecognized_notice_never_identifies_an_old_writer(self):
        compare = self.comparison(38)
        for mode in ("unrelated", "unrecognized", "unbound-target"):
            with self.subTest(mode=mode), patch("test_delivery_isolated_observations.fixture_reply", controlled_reply):
                s = Stream(38)
                frames = failure_frames(s, "release-0", "release-1", "settled", "view:deliver")
                f = frames["release-0"]
                if mode == "unrelated":
                    f["signals"]["candidate_alert"] = None
                elif mode == "unrecognized":
                    f["signals"]["alerts"][0][2] = f["errors"][0] = "Different notice"
                else:
                    f["label"] = "Different target"
                proof = compare(s)
                self.assertEqual(proof["recorded"]["error/release-0.origin"], "unproven")
                self.assertIn("window/candidate-error.consistent", proof["unproven"])
                self.assertFalse(proof["matched"])

    def test_delivered_target_needs_actual_exposure_on_both_frozen_paths(self):
        for n in (13, 14):
            for route in ("direct", "window"):
                d = definition(n)
                compare = self.comparison(n, browse_packet(d, route))
                for issue in ("plain", "move", "partial", "obscured", "zero", "outside"):
                    with self.subTest(n=n, route=route, issue=issue):
                        s, frames = controlled_stream(n)
                        move_target(frames["view:deliver"], issue)
                        proof = compare(s)
                        shown = issue in ("plain", "move", "partial")
                        self.assertIs(proof["matched"], shown)
                        self.assertIs(proof["checks"]["window/latest.visible"], shown)
                        if issue == "obscured":
                            self.assertIn("window/obsolete.unaffected", proof["unproven"])
                        v = proof["values"]["view/4:deliver"]
                        self.assertEqual(v["option_layout"][0][:3], [0, True, shown])
                        self.assertIs(v["option_layout"][0][4], issue in ("plain", "move"))
                        self.assertEqual(len(business.rules.options(v, "dom")), 1)
                        self.assertNotEqual(proof["events"], proof["actual"])

    def test_each_scrollport_is_measured_and_cannot_defeat_fixed_clipping(self):
        s, frames = controlled_stream(13)
        f = frames["view:open"]
        f["signals"].update(list=[0, 0, 320, 320, 80, 800, "listbox"], list_owner=[ui.PICKER+"menu", "DIV"])
        list_page(f)
        for i, box in enumerate(f["boxes"]):
            box[3] = 40*i
            clip = ["list", "0", "0", 320, 80, "hidden", "auto", [0, 0, 320, 800]]
            f["surfaces"][i][2] = i < 2
            f["signals"]["details"][i][9] = geometry(box, i, clips=[clip], probes=None if i < 2 else [])
        def project():
            s.reanchor()
            return read(s)["values"]["view/0:open"]
        page = project()
        self.assertEqual([len(business.rules.options(page, layer)) for layer in ("visible", "reachable")], [2, 20])
        self.assertTrue(business.rules.offered(page, range(1, 21)))
        # A non-scrollable inner clip travels with the row and remains clipped.
        chain = f["signals"]["details"][3][9][1]
        chain.insert(0, ["clip", "0", "0", 320, 80, "visible", "hidden", None])
        self.assert_reading(f, conflict=True)  # a direct child has no intervening clip
        list_page(f, gaps=(3,))
        self.assertFalse(business.rules.offered(project(), range(1, 21)))
        chain.pop(0)
        list_page(f)
        chain[0][-1][1] = 1
        with self.assertRaises(Blocked):
            project()
        chain[0][-1][1] = 0
        f["surfaces"][3][2] = True
        with self.assertRaises(Blocked):
            project()

    def test_strict_subpixel_edges_and_occlusion_are_rechecked_independently(self):
        s = Stream(27)
        frame = next(r["state"] for r in s.rows if r.get("name") == "geometry" and r["event"] == "view")
        departments(s, frame, [3])
        box = frame["boxes"][0]
        box[2], box[4] = frame["width"]-100, 101
        details = frame["signals"]["details"][0]
        details[9] = geometry(box, 0)
        prefix = "view/1:geometry/first-option."
        for excess in (".125", ".015625"):
            details[9][3][2] = str(frame["width"])+excess
            s.reanchor()
            measured = read(s)
            self.assertEqual(measured["values"]["view/1:geometry"]["edge_offsets"][0][2], "0"+excess)
            self.assertFalse(measured["checks"][prefix+"inside-x"])
            self.assertTrue(measured["checks"][prefix+"visible"])
            self.assertTrue(measured["checks"][prefix+"inside-y"])
        details[9][3][2] = str(frame["width"])
        s.reanchor()
        with self.assertRaisesRegex(Blocked, "conflicting-directory-edges"):
            read(s)
        box[4] = 100
        s.reanchor()
        self.assertTrue(read(s)["checks"][prefix+"inside-x"])
        for invalid in ("NaN", "1e999", "0x1", 0, False):
            details[9][3][0] = invalid
            s.reanchor()
            with self.assertRaises(Blocked):
                read(s)

    def test_browse_history_separates_delay_regression_unidentified_and_uncaptured(self):
        for route in ("direct", "window"):
            compare = self.comparison(13, browse_packet(definition(13), route))
            for point in ("release-0", "settled", "view:deliver"):
                with self.subTest(route=route, point=point):
                    s, frames = controlled_stream(13)
                    frame = frames[point]
                    batch = deepcopy(frame)
                    batch["signals"]["watch"] = None
                    move_target(batch, "outside")
                    watch = frame["signals"]["watch"]
                    watch["changes"] = [dict(ordinal=1, at=watch["at"], cause="mutation", removed=[], state=batch)]
                    for f in frames.values():
                        other = f["signals"]["watch"]
                        if other and other["slot"] >= watch["slot"]:
                            other["cursor"] = 1
                    withdrawn = compare(s)
                    self.assertTrue(withdrawn["checks"]["window/latest.visible"])
                    self.assertEqual(withdrawn["recorded"]["window/obsolete.effect"], "regressed")
                    self.assertFalse(withdrawn["matched"])
                    batch["boxes"][0] = frame["boxes"][0][:]
                    move_target(batch, "plain")
                    watch["changes"][0]["removed"] = [batch["boxes"][0][0]]
                    unknown = compare(s)
                    self.assertIsNone(unknown["checks"]["window/obsolete.unaffected"])
                    self.assertEqual(unknown["recorded"]["window/obsolete.effect"], "unproven")
                    self.assertFalse(unknown["matched"])
                    watch["changes"].clear()
                    with self.assertRaises(Blocked):
                        compare(s)
            s, frames = controlled_stream(13)
            latest = frames["release-1"]
            for group in (latest["boxes"], latest["surfaces"], latest["options"],
                          latest["signals"]["options"], latest["signals"]["details"]):
                group.clear()
            delayed = compare(s)
            self.assertTrue(delayed["checks"]["window/obsolete.unaffected"])
            self.assertEqual(delayed["recorded"]["window/obsolete.condition"], "awaiting-paint")
            self.assertEqual(delayed["recorded"]["window/obsolete.effect"], "deferred")
            self.assertIs(delayed["matched"], route == "window")
            frames["release-0"]["query"] = "unrelated"
            self.assertIsNone(compare(s)["checks"]["window/obsolete.unaffected"])

    def test_closed_panel_open_scroll_return_and_escape_are_one_release(self):
        for n in (48, 183):
            compare = self.comparison(n)
            s, _ = inspection_stream(n)
            inspected = compare(s)
            self.assertTrue(inspected["matched"], inspected["differences"])
            for index in s.p["order"][s.p["order"].index(2):]:
                point = "release-"+str(index)
                f = inspected["values"]["state/"+point]
                self.assertEqual(f["members"], [])
                self.assertEqual(len(f["presented"]), 2)
                self.assertEqual([row[1] for row in f["trail"]], ["open", "advance", "back", "close"])
                self.assertEqual(inspected["checks"]["presentation/"+point+".choices"], "current")
                self.assertEqual(inspected["recorded"]["dom/"+point+".choices"], "empty")
            counts = s.check()
            self.assertEqual((counts["checkpoints"], counts["groups"], counts["states"], counts["put"]),
                             (1, 1, 4, 0))
            self.assertEqual((counts["release"], counts["upstream"]), (3, 3))

    def test_hits_are_local_to_one_node_and_exact_coordinates_in_one_read(self):
        compare = self.comparison(48)
        for issue in ("centre", "clipped", "adjacent", "absent", "fractional", "empty",
                      "other-node", "row-covered"):
            with self.subTest(issue=issue):
                s, _ = inspection_stream(48)
                opened, _, returned, closed = (r["state"] for r in s.rows if r["event"] == "panel")
                details = closed["signals"]["details"][0][9]
                point = closed["signals"]["panel"]
                self.assertEqual((details[3], point["point"]), (["10", "20", "170", "52"], [90, 36]))
                if issue in ("clipped", "adjacent"):
                    # The first clipped quadrant hits (90,36) only at left=70.
                    x = "70" if issue == "clipped" else "70.125"
                    details[1] = [["clip", x, "32", 80, 16, "hidden", "clip", None]]
                    details[2][0] = False
                elif issue in ("other-node", "row-covered"):
                    # Wheel target is the scroll container, not the row at its centre.
                    opened["signals"]["panel"]["wheel"] = [90, 116]
                    opened["surfaces"][1][2] = False
                    next(e for e in s.rows if e.get("input_type") == "wheel").update(x=90, y=116)
                    if issue == "row-covered":
                        # Otherwise the return trip witnesses this row's own centre.
                        returned["surfaces"][1][2] = False
                else:
                    closed["surfaces"][0][2] = False
                    if issue == "absent":
                        point["point"] = None
                    elif issue == "fractional":
                        # The outward integer box is unchanged. Only the wrapper
                        # point, not the actual surface centre, is floored.
                        details[3][0] = "10.125"
                    elif issue == "empty":
                        closed["boxes"][0][2:6:2] = [90, 0]
                        details[3][::2] = ["90", "90"]
                        details[2] = []
                if issue in ("centre", "clipped", "empty"):
                    with self.assertRaisesRegex(Blocked, "conflicting-directory-hit"):
                        compare(s)
                else:
                    result = compare(s)
                    self.assertEqual(result["matched"], issue != "row-covered")
                    if issue == "row-covered":
                        self.assertEqual(result["differences"], ["presentation/release-2.available"])

    def test_selector_occurrences_bind_the_first_box_and_every_unboxed_hint(self):
        for inside, name in product((True, False), (ui.WRAPPER, "extra-peer")):
            with self.subTest(inside=inside, name=name):
                s, frames = controlled_stream(48)
                f = frames["issued"]
                sibling_focus(f, key=name, inside=inside)
                s.reanchor()
                self.assert_reading(f)
                self.assertEqual(s.check()["checkpoints"], 1)
                self.assertFalse(read(s)["unproven"])
                if name != ui.WRAPPER:
                    continue
                p = f["signals"]["panel"]
                for copies in (None, [], [[True, not inside, None, 0]], [[False, inside, None, 0]],
                               [[False, not inside, None]], [[False, not inside, None, 0, 0]],
                               [[False, not inside, None, False]], [[0, not inside, None, 0]],
                               [[False, not inside, 0, 0]], [[False, True, None, 0], [False, True, None]]):
                    p["copies"] = copies
                    self.assert_reading(f, conflict=True)
                del p["copies"]
                self.assert_reading(f, conflict=True)

    def test_first_selector_may_be_unboxed_when_a_namesake_has_the_only_box(self):
        s, frames = controlled_stream(48)
        f = frames["issued"]
        sibling_focus(f)
        d = f["signals"]
        d["approver"] = [False, False]
        d["panel"]["copies"] = [[False, True, 0, 0]]
        f["boxes"][0][1] = False
        hint_queries(f, following=[ui.WRAPPER, True, "", 0])
        self.assert_reading(f)
        s.reanchor()
        view = self.comparison(48)(s)["values"]["state/issued"]
        self.assertEqual(view["approver"], [False, False])
        self.assertTrue(view["controls"][0][1])
        self.assertFalse(business.rules.enabled(view, ui.WRAPPER))
        d["panel"]["point"] = [90, 36]
        self.assert_reading(f, conflict=True)
        d["panel"]["point"] = None
        d["approver"] = [True, True]
        self.assert_reading(f, conflict=True)

    def test_nearest_name_can_come_from_a_branch_inside_the_selector(self):
        keys = (None, "extra-parent", ui.ENTRY, ui.SECTION, ui.WRAPPER, ui.MEMBER+"a")
        for chooser, key in product((False, True), keys):
            with self.subTest(chooser=chooser, key=key):
                s, frames = controlled_stream(48)
                f = frames["issued"]
                menu_focus(f, key, chooser=chooser)
                s.reanchor()
                self.assert_reading(f)
                self.assertEqual(s.check()["checkpoints"], 1)
                self.assertFalse(read(s)["unproven"])
                d = f["signals"]
                if key == ui.WRAPPER:
                    # Same name, different reference. The extra occurrence
                    # is the second notice, not the first selector.
                    d["list_refs"][0][6] = d["list_refs"][0][3]
                    self.assert_reading(f, conflict=True)
                elif key in ui.COUNTED:
                    d["panel"]["focus"] = "other"
                    self.assert_reading(f, conflict=True)
                    f[ui.COUNTED[key]] += 1
                    self.assert_reading(f)

    def test_counted_ancestors_need_an_eligible_position_on_the_correct_side(self):
        for key, phase in product(ui.COUNTED, ("inside", "input")):
            for make in (counted_focus, sibling_focus):
                with self.subTest(key=key, phase=phase, make=make.__name__):
                    _, frames = controlled_stream(48)
                    f = frames["issued"]
                    make(f, key=key)
                    p = f["signals"]["panel"]
                    p["focus"] = phase
                    if phase == "input":
                        f["focused_tag"] = "INPUT"
                        p["filter"] = ""
                    # The only known node is the first, unfocused leaf
                    # listbox or a sibling of the first selector.
                    self.assert_reading(f, conflict=True)
                    f[ui.COUNTED[key]] += 1
                    self.assert_reading(f)

    def test_unboxed_menu_notice_cannot_reuse_a_count_spent_on_external_alerts(self):
        for key, field in ui.COUNTED.items():
            _, frames = controlled_stream(48)
            f = frames["issued"]
            row = [key, False, "", None]
            hint_queries(f, messages=[(row, "DIV", False)], alerts=[row, row], adjacent=0)
            list_tree(f, [(0, None), ("popup", 0), ("h1", None), ("menu", None), ("h0", "menu")],
                      first=None, owner=None, aliases={2: "h0"})
            f.update(focused=key, focused_tag="DIV")
            f["signals"]["panel"]["focus"] = "inside"
            # The first alert is the selector's next sibling. The second
            # follows it in document order. Neither can be inside.
            f[field] = 2
            self.assert_reading(f, conflict=True)
            f[field] = 3
            self.assert_reading(f)

    def test_counted_notices_and_alerts_share_the_same_preorder(self):
        for key, listed, partial, words in product(ui.COUNTED, (True, False), (True, False), (("X", "Y"), ("X", "X"))):
            with self.subTest(key=key, listed=listed, partial=partial, words=words):
                _, frames = controlled_stream(48)
                f = frames["issued"]
                counted_notices(f, key, listed=listed, partial=partial, words=words)
                self.assert_reading(f)
                alerts = f["signals"]["alerts"]
                alerts.reverse()
                self.assert_reading(f, conflict=words[0] != words[1])
                alerts.reverse()
                # Even identical strings cannot justify swapping the two references.
                refs = f["signals"]["list_refs"][0]
                refs[-2:] = refs[-2:][::-1]
                self.assert_reading(f, conflict=True)
                f["signals"]["list_refs"] = None
                self.assert_reading(f, conflict=True)

    def test_counted_peer_cannot_reuse_an_occurrence_within_the_selector(self):
        for key, alert, inner, peer in product(ui.COUNTED, (False, True), (1, 2), (None, "extra-peer")):
            with self.subTest(key=key, alert=alert, inner=inner, peer=peer):
                s, frames = controlled_stream(48)
                f = frames["issued"]
                counted_peer(f, key, alert=alert, inner=inner, peer=peer)
                self.assert_reading(f)
                s.reanchor()
                self.assertFalse(read(s)["unproven"])
                f[ui.COUNTED[key]] -= 1
                self.assert_reading(f, conflict=True)

    def test_unlisted_overlap_needs_exact_scope_and_query_membership(self):
        for issue in ("list", "owner", "match", "role", "membership", "parent", "reuse", "outside"):
            with self.subTest(issue=issue):
                _, frames = controlled_stream(48)
                f = frames["issued"]
                counted_notices(f, ui.ENTRY, partial=True, words=("", ""))
                refs, rows, matches = f["signals"]["list_refs"]
                if issue in ("list", "owner"):
                    refs[1 if issue == "list" else 2] = refs[0]
                elif issue == "match":
                    matches.append(refs[-3])
                elif issue == "role":
                    rows[refs[-4]-1][1] |= 2
                elif issue == "membership":
                    rows[refs[-3]-1][1] ^= 8
                elif issue == "parent":
                    rows[refs[-1]-1][0] = refs[0]  # an unlisted alert under the menu
                elif issue == "reuse":
                    refs[-1] = refs[-2]
                else:
                    rows[refs[-3]-1][0] = 0
                self.assert_reading(f, conflict=True)

    def test_two_counted_queries_share_one_order_even_without_a_selector(self):
        f = Stream(213).row("view")["state"]
        rows = [[key, False, "", None] for key in ui.COUNTED]
        f.update(entry=1, section=1)
        hint_queries(f, messages=[(row, "DIV", False) for row in rows], alerts=rows)
        list_tree(f, [("menu", None), ("h0", "menu"), ("h1", "menu")],
                  first=None, owner=None, aliases={2: "h0", 3: "h1"})
        self.assert_reading(f)
        d = f["signals"]
        d["alerts"].reverse()
        # Both names have the same frequency, even after exchanging the references.
        refs = d["list_refs"][0]
        refs[-2:] = refs[-2:][::-1]
        self.assert_reading(f, conflict=True)
        hint_queries(f, messages=[(rows[0], "DIV", False)], alerts=rows[1:])
        self.assert_reading(f, conflict=True)
        d["list_refs"] = None
        self.assert_reading(f)

    def test_active_element_and_nearest_control_are_one_ancestry_not_one_tag(self):
        selector, pagination = ui.APPROVER+"select", ui.PICKER+"pagination"
        for focus, name, tag, next_button, valid in (
                ("body", None, "BODY", False, True), ("other", None, None, False, True),
                ("other", ui.TRIGGER, "BUTTON", False, True), ("inside", selector, "DIV", False, True),
                ("other", pagination, "BUTTON", False, True), ("other", pagination, "BUTTON", True, True),
                ("inside", ui.APPROVER+"option-1", "LI", False, True),
                ("other", ui.APPROVER+"option-1", "LI", False, False),
                ("inside", None, "DIV", False, False), ("other", None, "BODY", False, False),
                ("other", selector, "DIV", False, False), ("inside", ui.SAVE, "BUTTON", False, False),
                ("body", ui.TRIGGER, "BODY", False, False), ("other", ui.TRIGGER, None, False, False),
                ("input", selector, "INPUT", True, False), ("inside", pagination, "BUTTON", True, False),
                ("other", ui.PICKER+"search", "INPUT", True, False)):
            with self.subTest(focus=focus, name=name, tag=tag, next_button=next_button):
                s, frames = inspection_stream(48)
                f = frames["settled"]
                f.update(focused=name, focused_tag=tag, focused_next=next_button)
                if name == pagination:
                    f.update(pager="Page 1", disabled=False)
                f["signals"]["panel"]["focus"] = focus
                s.reanchor()
                if valid:
                    self.assertEqual(s.check()["checkpoints"], 1)
                else:
                    with self.assertRaisesRegex(Blocked, "conflicting-directory-focus"):
                        read(s)

    def test_focus_on_the_unique_chooser_starts_at_the_input_itself(self):
        for n in (48, 183):
            compare = self.comparison(n)
            s, frames = controlled_stream(n)
            f = frames["release-2"]
            shared_read(s, f, "focus-self")
            signals = f["signals"]
            field = signals["messages"][0][0]
            outer = f["boxes"][0][0]
            for name in (field, outer, None, ui.APPROVER+"unrelated"):
                with self.subTest(n=n, name=name):
                    f["focused"] = name
                    s.reanchor()
                    self.assert_reading(f, conflict=name != field)
                    if name == field:
                        self.assertEqual(s.check()["groups"], 1)
                        result = compare(s)
                        self.assertTrue(result["matched"])
                        self.assertEqual(result["values"]["state/release-2"]["focus"][0], field)
                    else:
                        for operation in (s.check, lambda: read(s), lambda: compare(s)):
                            with self.assertRaisesRegex(Blocked, "conflicting-directory-focus"):
                                operation()

    def test_menu_and_nearest_named_input_are_one_read(self):
        for n in (48, 183):
            compare = self.comparison(n)
            for case in ("menu-missing", "menu-option", "menu-listed", "menu-backward",
                         "menu-unboxed", "menu-late", "menu-nearer"):
                with self.subTest(n=n, case=case):
                    s, frames = controlled_stream(n)
                    f = frames["release-2"]
                    shared_read(s, f, case)
                    s.reanchor()
                    conflict = case in ("menu-missing", "menu-late", "menu-backward")
                    self.assert_reading(f, conflict=conflict)
                    if conflict:
                        for operation in (s.check, lambda: read(s), lambda: compare(s)):
                            with self.assertRaises(Blocked):
                                operation()
                    else:
                        self.assertEqual(s.check()["checkpoints"], 1)
                        self.assertTrue(compare(s)["matched"])

    def test_menu_spanning_both_sides_of_the_popup_covers_all_members(self):
        for listing, omitted, separate in product((False, True), repeat=3):
            with self.subTest(listing=listing, omitted=omitted, separate=separate):
                _, frames = controlled_stream(48)
                f = frames["release-2"]
                focus_chain(f, ())
                d = f["signals"]
                extra = [ui.APPROVER+"option-external", False, "", None]
                d["members"].append(extra)
                f["fullChoices"].append("")
                d["panel"]["rows"].append(False)
                d["hints"].append(None)
                d["messages"].append(extra[:3])
                d["message_nodes"].append(["SPAN", False])
                if listing:
                    # The first listbox may be an earlier unboxed sibling.
                    d.update(list=[0, 0, 0, 0, 0, 0, "listbox"], list_owner=[ui.PICKER+"menu", "DIV"])
                if omitted:
                    d["details"][d["members"][1][3]][1] = None
                if separate:
                    # No shared hit or focus ties the menu to the popup.
                    f.update(focused="outside", focused_tag="DIV")
                    d["panel"]["focus"] = "other"
                    slot = d["hints"][0]
                    f["boxes"][slot][3] = 210
                    d["details"][slot][9] = geometry(f["boxes"][slot])
                if listing:
                    tree = ([(0, None), ("popup", 0), (1, "popup"), (2, "popup"), ("menu", None),
                             ("list", "menu"), (3, "menu")] if separate else
                            [(0, None), ("menu", 0), ("list", "menu"), ("popup", "menu"),
                             (1, "popup"), (3, 1), (2, "popup")])
                    list_tree(f, tree + [("m2", "menu")], aliases={1: "m2"})
                self.assert_reading(f, conflict=not separate and (not listing or omitted))

    def test_unboxed_notice_needs_a_shared_position_with_the_input(self):
        # The branch before the input cannot straddle an omitted named
        # box. A late namesake must fit inside the active row together
        # with every intervening element, including those with empty text.
        for early, late, alert in product((False, True), ("after", "before", "title"), (False, True)):
            with self.subTest(early=early, late=late, alert=alert):
                _, frames = controlled_stream(48)
                f = frames["release-2"]
                focus_chain(f, ())
                d = f["signals"]
                first, second = d["members"]
                slot = d["hints"][0]
                for seq in (f["boxes"], f["surfaces"], d["details"]):
                    seq[slot][0] = "notice-1"
                twin = [ui.APPROVER+"option-twin", False, "", None]
                gap = [ui.APPROVER+"option-gap", False, 10, 60, 160, 32]
                f["boxes"].insert(1, gap)
                f["surfaces"].insert(1, [gap[0], "hidden", False, None])
                d["details"].insert(1, [gap[0], "option" if early else None, None, None, None,
                                        160, 160, 32, 32, geometry(gap, probes=[False]*4)])
                first[3] += 1
                second[3] += 1
                f["choices"].insert(0, "")
                if late == "title":
                    d["details"][0][3] = "nested"
                    d["details"][second[3]][2:4] = ["nested", "nested"]
                    second[2] = f["choices"][-1] = ""
                    f["selected"] = first[2]
                rows = [twin, [gap[0], False, "", 1], first, second]
                rows.insert(3 if late == "before" else 4, twin.copy())
                d["members"] = rows
                d["panel"]["rows"] = [True]*len(rows)
                f["fullChoices"] = [row[2] for row in rows]
                inp = [None, True, "", slot+1]
                hint_queries(f, messages=[(twin, "SPAN", False), (inp, "INPUT", False)],
                             alerts=[twin] if alert else [])
                self.assert_reading(f, conflict=not early and late != "before")

    def test_nearest_focus_uses_one_occurrence_for_the_entire_chain(self):
        for n in (48, 183):
            compare = self.comparison(n)
            for case in ("nearer", "farther", "apart", "intervening", "too-late"):
                with self.subTest(n=n, case=case):
                    s, frames = controlled_stream(n)
                    f = frames["release-2"]
                    shared_read(s, f, case)
                    s.reanchor()
                    conflict = case in ("farther", "too-late")
                    self.assert_reading(f, conflict=conflict)
                    if conflict:
                        for operation in (s.check, lambda: read(s), lambda: compare(s)):
                            with self.assertRaisesRegex(Blocked, "conflicting-directory-focus"):
                                operation()
                    else:
                        self.assertEqual(s.check()["checkpoints"], 1)
                        self.assertTrue(compare(s)["matched"])

    def test_short_focus_chains_distinguish_named_and_anonymous_elements(self):
        # The full row query rules out another occurrence. At one point
        # successively shorter words force nesting. At separate points
        # the spans may form a sibling branch before the input instead.
        _, frames = controlled_stream(48)
        for depth in range(3):
            for names in product((None, "caption", "nested"), repeat=depth):
                for own, apart in product((None, "caption"), (False, True)):
                    f = deepcopy(frames["release-2"])
                    focus_chain(f, names, own=own, apart=apart)
                    row = f["focused"]
                    nearest = own or (row if apart else next((n for n in reversed(names) if n), row))
                    for claim in dict.fromkeys((row, nearest, "unmeasured")):
                        with self.subTest(names=names, own=own, apart=apart, claim=claim):
                            f["focused"] = claim
                            # An unmeasured nearer id cannot be excluded
                            # unless the input itself has an attribute.
                            invalid = claim != nearest and (own is not None or claim == row)
                            self.assert_reading(f, conflict=invalid)

    def test_focused_next_needs_the_class_not_the_literal_hint_id(self):
        # A box preceding the first row is from the original controls
        # query. A hint appended after that query can have id "next"
        # without being a button. Separate points need not imply ancestry.
        for case in ("paging-parent", "paging-apart", "paging-hint", "literal-next"):
            with self.subTest(case=case):
                s, frames = controlled_stream(48)
                f = frames["release-2"]
                shared_read(s, f, case)
                s.reanchor()
                conflict = case in ("paging-parent", "paging-hint")
                self.assert_reading(f, conflict=conflict)
                if conflict:
                    with self.assertRaises(Blocked):
                        read(s)
                else:
                    self.assertEqual(s.check()["checkpoints"], 1)

    def test_closest_focus_combines_text_ranges_across_distinct_hit_points(self):
        _, frames = controlled_stream(48)
        for word, first, conflict in (("abcd", "caption", True), ("abcd", "", True),
                                      ("abcd", None, False), ("abcdcd", "caption", False)):
            with self.subTest(word=word, first=first):
                f = deepcopy(frames["release-2"])
                focus_chain(f, (first, None))
                d = f["signals"]
                d["members"][0][2] = f["fullChoices"][0] = f["choices"][0] = word
                f["selected"] = " ".join(f["fullChoices"])
                d["messages"][0][2], d["messages"][1][2] = "bcd", "cd"
                # The first span hits the row centre, the other span
                # and input hit a different point in that row. Only a
                # separate 'cd' lets the first span remain a sibling.
                for j, slot in enumerate(d["hints"]):
                    box = f["boxes"][slot]
                    box[2:] = [40, 102, 20, 12] if j else [80, 110, 20, 12]
                    d["details"][slot][5:] = [20, 20, 12, 12, geometry(box)]
                self.assert_reading(f, conflict=conflict)

    def test_equal_text_needs_actual_order_and_aliases_need_a_common_position(self):
        _, frames = controlled_stream(48)
        for pos in (None, 1, 2):
            f = deepcopy(frames["release-2"])
            focus_chain(f, ("caption",))
            d = f["signals"]
            d["messages"][0][2] = d["members"][0][2]
            if pos is not None:
                # A named control has a true document-order position.
                # A plain hint appended after the controls does not.
                key = ui.APPROVER+"caption"
                d["messages"][0][0] = key
                for seq in (f["boxes"], f["surfaces"], d["details"]):
                    seq.insert(pos, seq.pop(d["hints"][0]))
                    seq[pos][0] = key
                d["hints"][0] = pos
                for member in d["members"]:
                    member[3] += int(member[3] >= pos)
            self.assert_reading(f, conflict=pos == 2)
        f = deepcopy(frames["release-2"])
        focus_chain(f, ("caption",), alias=1)
        d = f["signals"]
        d["members"].append([f["focused"], False, "", None])
        d["panel"]["rows"].append(True)
        f["fullChoices"].append("")
        # One namesake fits the text but is too late. A different
        # occurrence is early enough but cannot fit under the caption.
        for size in (6, 3):
            d["members"][1][2] = f["fullChoices"][1] = d["members"][0][2][-size:]
            self.assert_reading(f, conflict=size == 6)
        d["panel"]["focus"] = "inside"  # A different input may be active.
        f["focused"] = d["members"][0][0]
        self.assert_reading(f)

    def test_focus_uses_tag_role_and_containment_not_a_name_or_earlier_read(self):
        s, frames = controlled_stream(48)
        f = frames["release-2"]
        shared_read(s, f, "focus-self")
        d = f["signals"]
        key = ui.APPROVER+"nested"
        for seq in (f["boxes"], f["surfaces"], d["details"]):
            seq[1][0] = key
        d["messages"][0][0] = key
        f["focused"] = key
        self.assert_reading(f)
        # A named DIV can contain the unnamed input or be a sibling.
        d["message_nodes"][0][0] = "DIV"
        self.assert_reading(f)
        f["focused"] = f["boxes"][0][0]
        self.assert_reading(f)
        d["message_nodes"][0][0] = "INPUT"
        d["details"][1][1] = "searchbox"
        self.assert_reading(f)
        d["details"][1][1] = "combobox"
        self.assert_reading(f, conflict=True)
        # Another input or a deeper node is not the chooser. Equal ids
        # need not denote the same node, even with an identical tag.
        d["panel"]["focus"] = "inside"
        for tag in ("INPUT", "SPAN"):
            f.update(focused=key, focused_tag=tag)
            self.assert_reading(f)
        d["panel"]["focus"] = "other"
        f.update(focused=None, focused_tag="INPUT")
        self.assert_reading(f)
        # A box after the last owned row is not necessarily a descendant.
        later = frames["settled"]
        node = hint_node(later, key, "", role="combobox")
        hint_queries(later, messages=[(node, "INPUT", False)])
        later["signals"]["panel"]["focus"] = "input"
        later.update(focused=later["boxes"][0][0], focused_tag="INPUT")
        self.assert_reading(later)
        s.reanchor()
        self.assertEqual(s.check()["checkpoints"], 1)

    def test_focus_uses_all_possible_occurrences_after_tree_reconciliation(self):
        s, frames = controlled_stream(48)
        f = frames["release-2"]
        caption = f["selected"]
        member(s, f, 1, 3, hidden=True)
        d = f["signals"]
        d["panel"]["rows"][-1] = False
        f.update(focused=d["members"][-1][0], focused_tag="SPAN", selected=caption)
        d["panel"]["focus"] = "other"
        self.assert_reading(f)
        d["panel"]["focus"] = "inside"
        self.assert_reading(f, conflict=True)  # This row cannot be in the wrapper's text.
        f["selected"] += " "+d["members"][-1][2]
        self.assert_reading(f)
        # The only occurrence is before an intervening, different row.
        # The last row needs a possible position in the complete order.
        d["members"][-1][2] = f["fullChoices"][-1] = d["members"][0][2]
        f["selected"] = caption
        self.assert_reading(f, conflict=True)
        f["selected"] += " "+d["members"][-1][2]
        self.assert_reading(f)

        f = frames["issued"]
        member(s, f, 1, 3)
        d = f["signals"]
        row = d["members"][0]
        row[1] = d["panel"]["rows"][0] = False
        f["surfaces"][1][1] = "hidden"
        f.update(focused=row[0], focused_tag="SPAN")
        f["boxes"][1][2:] = f["boxes"][0][2:]
        d["details"][1][9] = geometry(f["boxes"][1])
        d["panel"]["focus"] = "inside"
        self.assert_reading(f)
        d["panel"]["focus"] = "other"
        self.assert_reading(f, conflict=True)  # A shared hit forced containment.
        member(s, f, 1, 3, hidden=True)
        d["panel"]["rows"][-1] = False
        self.assert_reading(f)  # A distinct unboxed namesake need not be inside.

    def test_chooser_focus_distinguishes_an_unnamed_hint_from_an_empty_attribute(self):
        s, frames = controlled_stream(48)
        f = frames["release-2"]
        d = f["signals"]
        f.update(focused=ui.APPROVER+"select", focused_tag="INPUT")
        d["panel"]["focus"] = "input"
        node = hint_node(f, "notice-0", "", role="combobox")
        node[0] = None
        slot = node[3]
        d["details"][slot][4] = "true"
        hint_queries(f, messages=[(node, "INPUT", False)])
        # A shared hit and the two textContent readings place the input
        # inside the selector despite the independent hint append order.
        f["boxes"][slot][2:] = f["boxes"][0][2:]
        d["details"][slot][9] = geometry(f["boxes"][slot])
        # The menu is named and cannot contain the first selector
        # with its listbox here. A nearer, unboxed namesake can be
        # an option around the input, excluded from the notices.
        self.assert_reading(f, conflict=True)
        d["panel"]["copies"] = [[True, True, None]]
        self.assert_reading(f)
        d["panel"]["copies"] = []
        f["focused"] = "another-level"  # No direct parent in this read.
        self.assert_reading(f)
        f["focused"] = None  # A named wrapper necessarily exists.
        self.assert_reading(f, conflict=True)
        for seq in (f["boxes"], f["surfaces"], d["details"]):
            seq[slot][0] = ""
        d["messages"][0][0] = ""
        f["focused"] = ui.APPROVER+"select"
        self.assert_reading(f, conflict=True)
        f["focused"] = ""
        self.assert_reading(f)

    def test_chooser_identity_needs_a_unique_matching_descendant_in_this_read(self):
        s, frames = controlled_stream(48)
        f = frames["release-2"]
        shared_read(s, f, "focus-self")
        d = f["signals"]
        name = f["focused"]
        other = hint_node(f, name, "", role="combobox")
        d["details"][-1][4] = "true"
        first = d["messages"][0]+[1]
        # The same menu must also report the named wrapper when it
        # covers both a descendant and an input after that subtree.
        d.update(list=[0, 0, 320, 320, 100, 100, "listbox"], list_owner=[ui.PICKER+"menu", "DIV"])
        wrapper = [f["boxes"][0][0], True, f["selected"], 0]
        hint_queries(f, messages=[(wrapper, "DIV", False), (first, "INPUT", False), (other, "INPUT", False)])
        head = [("menu", None), ("list", "menu"), (0, "menu")]
        list_tree(f, head + [(1, 0), ("popup", 0), (2, "popup"), (3, "popup"), (4, "menu")])
        self.assert_reading(f)  # The second input can be outside.
        for seq in (f["boxes"], f["surfaces"], d["details"]):
            seq.insert(2, seq.pop())
        for row in d["members"]:
            row[3] += 1
        d["hints"][2] = 2
        list_tree(f, head + [(1, 0), (2, 0), ("popup", 0), (3, "popup"), (4, "popup")])
        self.assert_reading(f, conflict=True)  # Two inputs inside despite the non-null filter.
        d["details"][1][1] = "searchbox"
        self.assert_reading(f)
        d["hints"][1] = None
        d["messages"][1][1] = False
        for seq in (f["boxes"], f["surfaces"], d["details"]):
            del seq[1]
        for row in d["members"]:
            row[3] -= 1
        d["hints"][2] = 1
        list_tree(f, head + [("h1", 0), (1, 0), ("popup", 0), (2, "popup"), (3, "popup")])
        self.assert_reading(f)  # The unboxed tag has no independent role reading.
        f["focused"] = ui.APPROVER+"select"
        self.assert_reading(f, conflict=True)

    def test_chooser_conflict_in_an_interrupted_read_cannot_be_skipped(self):
        for case in ("focus-self", "focus-outer"):
            s, frames = controlled_stream(48)
            shared_read(s, frames["release-2"], case)
            last = next(r for r in s.rows if r.get("point") == "release-2")
            s.rows = s.rows[:last["seq"]]
            error = s.interrupt("TimeoutError")
            if case == "focus-outer":
                with self.assertRaisesRegex(Blocked, "conflicting-directory-focus"):
                    s.check()
            else:
                counts = s.check()
                self.assertEqual([counts[k] for k in ("checkpoints", "groups", "states")], [0, 0, 0])
                self.assertEqual(counts["first_error"], error)

    def test_focus_references_the_document_not_the_visible_or_owned_subset(self):
        compare = self.comparison(48)
        s, frames = inspection_stream(48)
        f = frames["settled"]
        signals = f["signals"]
        name = signals["members"][0][0]
        f.update(focused=name, focused_tag="LI")
        signals["panel"]["focus"] = "inside"
        first = compare(s)
        self.assertTrue(first["matched"])
        f["focused"] = name+"-absent"
        with self.assertRaisesRegex(Blocked, "conflicting-directory-focus"):
            compare(s)
        # A child has the row's nearest test id, not necessarily its tag.
        f.update(focused=name, focused_tag="SPAN")
        f["surfaces"][1][2] = False
        child = compare(s)
        self.assertTrue(child["matched"])
        self.assertNotEqual(child["events"], first["events"])
        self.assertEqual(child["values"]["state/settled"]["members"][0][3:5], [True, False])
        # An incomplete map cannot decide which of the rows the popup owns.
        signals["panel"]["rows"].pop()
        self.assertFalse(ui.focus_matches(f))
        with self.assertRaisesRegex(Blocked, "conflicting-directory-panel"):
            compare(s)
        signals["panel"]["rows"].append(True)
        # A dormant row can have no box. It may have the same id as an
        # exposed row, but membership alone does not identify the popup.
        member(s, f, 1, 1, hidden=True)
        signals["panel"]["focus"] = "other"
        with self.assertRaisesRegex(Blocked, "conflicting-directory-focus"):
            compare(s)
        signals["panel"]["rows"][-1] = False
        self.assertIsNone(compare(s)["values"]["state/settled"]["members"][-1][2])

    def test_resolved_references_use_their_own_selector_and_full_document(self):
        s = Stream(213)
        frame = next(e["state"] for e in s.rows if e["event"] == "view" and e["index"] == 1)
        signals = frame["signals"]
        frame.update(focused=ui.PICKER+"search", focused_tag="INPUT", query="", open="true")
        signals.update(list=[0, 0, 320, 320, 900, 960, "listbox"], list_owner=[ui.PICKER+"menu", "DIV"])
        departments(s, frame, range(1, 28))
        del frame["options"][25:]
        last = signals["options"][-1][0]
        signals["active"] = last
        s.reanchor()
        counts = s.check()
        self.assertEqual((counts["checkpoints"], counts["supplement"]), (0, s.p["supplement"]))
        self.assertEqual(read(s)["checks"]["view/1:key-Enter.focus"], "search")
        # The two selectors cannot substitute for each other even with an identical suffix.
        for missing in (ui.APPROVER+"option-"+s.cat.dept(27), ui.PICKER+"all", last+"-absent"):
            with self.subTest(missing=missing):
                signals["active"] = missing
                s.reanchor()
                with self.assertRaisesRegex(Blocked, "conflicting-directory-focus"):
                    s.check()
                signals["active"] = last
                frame["focused"] = missing
                s.reanchor()
                with self.assertRaisesRegex(Blocked, "conflicting-directory-focus"):
                    read(s)
        signals["options"].append([ui.PICKER+"all", False, "All"])
        list_page(frame)
        frame.update(focused=ui.PICKER+"all", focused_tag="BUTTON")
        s.reanchor()
        read(s)
        self.assertFalse(signals["list_focus"])
        signals["list_owner"] = None
        self.assertFalse(ui.focus_matches(frame))
        s.reanchor()
        with self.assertRaisesRegex(Blocked, "wrong-directory-controls"):
            read(s)
        signals["list_owner"] = [ui.PICKER+"menu", "DIV"]
        for wrong in (ui.TRIGGER, ui.PICKER+"pagination", ui.APPROVER+"select", ui.SAVE):
            with self.subTest(owner=wrong):
                signals["list_owner"][0] = wrong
                self.assertFalse(ui.focus_matches(frame))
                s.reanchor()
                with self.assertRaises(Blocked):
                    read(s)

    def test_resolved_control_requires_existence_not_visibility_or_activation(self):
        for name, field, present, absent in (
                (ui.SECTION, "section", 1, 0), ("quota-reset-department-select", "entry", 1, 0),
                (ui.SAVE, "save", False, None), (ui.TRIGGER+"-label", "label", "", None),
                (ui.PICKER+"error", "errorText", "", None), (ui.PICKER+"pagination", "pager", "", None),
                ("quota-reset-unmatched-representatives", "diagnostics", "", None)):
            with self.subTest(name=name):
                s = Stream(213)
                f = s.row("view")["state"]
                f.update(focused=name, focused_tag="SPAN")
                f[field] = present
                if field == "diagnostics":
                    f["signals"].update(diagnostic=[name, False, ""], hints=[None])
                s.reanchor()
                read(s)
                f[field] = absent
                if field == "diagnostics":
                    f["signals"].update(diagnostic=None, hints=[])
                s.reanchor()
                with self.assertRaisesRegex(Blocked, "conflicting-directory-focus"):
                    read(s)
        s = Stream(213)
        f = s.row("view")["state"]
        f.update(focused=ui.PICKER+"pagination", focused_tag="SPAN", focused_next=True, pager="Page 1", disabled=True)
        s.reanchor()
        read(s)
        f["disabled"] = None
        s.reanchor()
        with self.assertRaisesRegex(Blocked, "conflicting-directory-focus"):
            read(s)

    def test_passive_change_has_its_own_focus_even_when_parent_is_consistent(self):
        s, frames = controlled_stream(13)
        parent = frames["view:deliver"]
        watch = parent["signals"]["watch"]
        child = deepcopy(parent)
        child["signals"]["watch"] = None
        child.update(focused=ui.TRIGGER, focused_tag="BUTTON")
        watch["cursor"] += 1
        watch["changes"].append(dict(ordinal=watch["cursor"], at=watch["at"], cause="scroll",
                                      removed=[], state=child))
        s.reanchor()
        self.assertEqual(s.check()["checkpoints"], 1)
        child["focused_tag"] = "BODY"
        s.reanchor()
        with self.assertRaisesRegex(Blocked, "conflicting-directory-focus"):
            read(s)
        child.update(focused=parent["signals"]["options"][0][0], focused_tag="BUTTON")
        child.update(boxes=[], surfaces=[], options=[])
        child["signals"].update(details=[], options=[])
        s.reanchor()
        with self.assertRaisesRegex(Blocked, "conflicting-directory-focus"):
            read(s)
        child.update(focused=None, focused_tag="BODY", disabled=True, pager=None)
        s.reanchor()
        with self.assertRaisesRegex(Blocked, "missing-directory-pagination"):
            read(s)
        child["pager"] = ""
        s.reanchor()
        read(s)

    def test_failure_keeps_zero_counts_but_cannot_hide_a_contradictory_snapshot(self):
        for issue in ("timeout", "hit", "focus", "reference", "panel"):
            with self.subTest(issue=issue):
                s, frames = inspection_stream(48)
                last = next(e for e in s.rows if e.get("operation") == "close")
                s.rows = s.rows[:last["seq"]]
                if issue == "hit":
                    last["state"]["surfaces"][0][2] = False
                if issue == "focus":
                    frames["release-2"]["focused"] = ui.TRIGGER
                if issue == "reference":
                    last["state"]["signals"]["active"] = ui.APPROVER+"option-absent"
                if issue == "panel":
                    frames["release-2"]["signals"]["panel"]["filter"] = None
                error = s.interrupt("TimeoutError")
                if issue == "timeout":
                    counts = s.check()
                    self.assertEqual([counts[k] for k in ("checkpoints", "groups", "states")], [0, 0, 0])
                    self.assertEqual(counts["first_error"], error)
                else:
                    reason = "focus" if issue == "reference" else issue
                    with self.assertRaisesRegex(Blocked, "conflicting-directory-"+reason):
                        s.check()

    def test_before_release_cursor_separates_held_from_delivered_and_unknown(self):
        d = definition(13)
        spec = controlled_packet(d)
        condition = "window/obsolete.condition"
        effect = "window/obsolete.effect"
        for key, value in ((condition, "presented"), (effect, "preserved")):
            spec["record_only"]["relations"].remove(key)
            spec["checks"][key] = value
        compare = self.comparison(13, spec)
        same_look = Stream(13)
        controlled_frames(same_look)
        wrong_body = compare(same_look)
        self.assertFalse(wrong_body["matched"])
        self.assertTrue({condition, effect, "window/obsolete.unaffected"} <= set(wrong_body["unproven"]))
        spec["checks"][effect] = "unproven"
        with self.assertRaises(Blocked):
            business.expectation(definition=d, predicates=spec)
        spec["checks"][effect] = "preserved"
        for index in (0, 1):
            s, frames = controlled_stream(13)
            frame = frames["release-"+str(index)]
            watch = frame["signals"]["watch"]
            batch = deepcopy(frame)
            batch["signals"]["watch"] = None
            watch["changes"] = [dict(ordinal=1, at=watch["at"], cause="mutation", removed=[], state=batch)]
            for f in frames.values():
                other = f["signals"]["watch"]
                if other and other["slot"] >= watch["slot"]:
                    other["cursor"] = 1
                    if other["cut"]:
                        other["cut"][1] = 1
            if index == 0:
                # Delayed display of the new result, drained before the
                # older request was released. It was already present at cut.
                previous = frames["release-1"]
                for group in (previous["boxes"], previous["surfaces"], previous["options"],
                              previous["signals"]["options"], previous["signals"]["details"]):
                    group.clear()
            verdict = compare(s)
            self.assertIs(verdict["matched"], index == 0)
            if index:
                self.assertEqual(verdict["checks"][effect], "conflict")
            watch["cut"][1] = 0
            later = compare(s)
            self.assertIs(later["matched"], index == 1)
            if not index:
                self.assertEqual(later["checks"][effect], "deferred")
                self.assertEqual(later["checks"][condition], "awaiting-paint")
            for broken in (None, [1-index, 0, watch["at"]], [index, 2, watch["at"]], [index, 0, -1]):
                watch["cut"] = broken
                with self.assertRaises(Blocked):
                    compare(s)

    def test_panel_points_keep_their_own_exact_rule_across_a_cut(self):
        for change in ("equal", "offset", "delta", "last", "continued", "between", "done", "cleanup"):
            with self.subTest(change=change):
                s, _ = inspection_stream(48)
                opened, advance, _, close = [r for r in s.rows if r["event"] == "panel"][:4]
                down = next(r for r in s.rows if r.get("input_type") == "pointerdown")
                wheel = s.rows[advance["seq"]-2]
                down.update(x=90.0, y=36.0)
                wheel.update(x=100.0, y=120.0)
                if change == "equal":
                    s.check()
                    read(s)
                    continue
                if change == "delta":
                    wheel["delta"] = float(wheel["delta"])
                if change == "offset":
                    wheel["x"] += 0.125
                if change in ("last", "continued"):
                    down["x"] += 0.125
                if change in ("last", "continued", "between", "done", "cleanup"):
                    stop = close if change in ("done", "cleanup") else opened
                    s.rows = s.rows[:stop["seq"]]
                    s.time = stop["us"]
                    if change not in ("last", "cleanup"):
                        s.emit("error", failure="page-error")
                    s.interrupt("TimeoutError")
                    if change == "cleanup":
                        s.rows.insert(-2, dict(s.rows[-3], failure="page-error"))
                        for i, row in enumerate(s.rows, 1):
                            row["seq"] = i
                if change in ("last", "between", "cleanup"):
                    self.assertEqual(s.check()["checkpoints"], 0)
                    with self.assertRaisesRegex(Blocked, "unobserved-business-step"):
                        read(s)
                else:
                    with self.assertRaises(Blocked) as failure:
                        s.check()
                    with self.assertRaisesRegex(Blocked, failure.exception.reason):
                        read(s)

    def test_interrupted_panel_read_cannot_be_split_or_prove_another_operation(self):
        for change in ("original", "before", "between", "after", "origin", "continued"):
            with self.subTest(change=change):
                s, _ = inspection_stream(48)
                opened, scroll = [r for r in s.rows if r["event"] == "panel"][:2]
                anchor = s.rows[opened["origin"]-1]
                inputs = s.rows[opened["origin"]:opened["seq"]-1]
                asset = next(r for r in s.rows if r.get("path") == "/assets/example.js" and r["event"] == "asset")
                if change == "origin":
                    opened["origin"] -= 1
                if change in ("before", "between", "after", "continued"):
                    # Save a real outstanding callback for the last finally read.
                    reply = next(r for r in s.rows if r["event"] == "response" and r["request"] == asset["request"])
                    stop = inputs[1] if change == "between" else inputs[0] if change == "before" else opened
                    for row in (reply, asset):
                        s.rows.remove(row)
                        s.rows.insert(s.rows.index(stop), row)
                cut = scroll if change == "continued" else opened
                s.rows = s.rows[:s.rows.index(cut)+1]
                order = {r["seq"]: i for i, r in enumerate(s.rows, 1)}
                for i, row in enumerate(s.rows, 1):
                    for key in ("request", "origin", "diagnostic"):
                        if type(row.get(key)) is int:
                            row[key] = order[row[key]]
                    row.update(seq=i, us=i)
                self.assertEqual(anchor["seq"], opened["origin"] + int(change == "origin"))
                s.time = len(s.rows)
                s.interrupt("TimeoutError")
                if change in ("between", "origin", "continued"):
                    with self.assertRaises(Blocked) as first:
                        s.check()
                    with self.assertRaisesRegex(Blocked, first.exception.reason):
                        read(s)
                else:
                    self.assertEqual(s.check()["checkpoints"], 0)
                    with self.assertRaisesRegex(Blocked, "unobserved-business-step"):
                        read(s)

    def test_panel_children_cannot_borrow_an_input_or_change_the_release(self):
        compare = self.comparison(48)
        for issue in ("target", "jump", "filter", "focus", "identity", "selection", "query",
                      "panel", "end", "trust", "wheel", "owner", "step", "role", "point", "on-close"):
            with self.subTest(issue=issue):
                s, frames = inspection_stream(48)
                opened, scroll, returned, closed = (r for r in s.rows if r["event"] == "panel")
                f = scroll["state"]
                panel_data = f["signals"]["panel"]
                if issue == "target":
                    f["label"] = "unrelated"
                elif issue == "jump":
                    scroll["amount"] += 1
                elif issue == "filter":
                    closed["state"]["signals"]["panel"]["filter"] = "changed"
                elif issue == "on-close":
                    member(s, closed["state"], 1, 1, hidden=True)
                elif issue == "selection":
                    panel_data["prefix"] = True
                elif issue == "focus":
                    f["focused_tag"] = "BUTTON"
                elif issue == "identity":
                    f["fullChoices"][0] = f["signals"]["members"][0][2] = "swapped"
                elif issue == "query":
                    frames["release-2"]["query"] = "changed"
                elif issue == "end":
                    closed["operation"] = "open"
                elif issue == "panel":
                    panel_data["id"] = "another"
                elif issue == "trust":
                    s.rows[opened["seq"]-2]["trusted"] = False
                elif issue == "wheel":
                    s.rows[scroll["seq"]-2]["target"] = ui.SAVE
                elif issue == "owner":
                    returned["origin"] -= 1
                elif issue == "step":
                    opened["index"] -= 1
                elif issue == "point":
                    frames["release-2"]["signals"]["panel"]["point"][1] += 1
                else:
                    panel_data["rows"][0] = False
                with self.assertRaises(Blocked):
                    compare(s)

    def test_row_enabled_and_hit_are_independent_of_the_displayed_subset(self):
        for issue in ("enabled", "disabled", "miss"):
            s, frames = controlled_stream(30)
            f = frames["release-1"]
            f["boxes"][1][1] = issue == "disabled"
            f["surfaces"][1][2] = issue != "miss"
            s.reanchor()
            proof = read(s)
            key = "presentation/release-1."
            self.assertEqual(proof["checks"][key+"choices"], "current")
            self.assertEqual(proof["checks"][key+"enabled"], "empty" if issue == "disabled" else "current")
            self.assertEqual(proof["checks"][key+"hit"], "empty" if issue == "miss" else "current")
            self.assertEqual(proof["checks"][key+"available"], "current" if issue == "enabled" else "empty")

    def test_unresolved_exposure_is_not_a_witness_of_an_empty_set(self):
        s, frames = controlled_stream(30)
        frame = frames["release-1"]
        frame["surfaces"][1][2] = False
        frame["signals"]["details"][1][9][2] = [False]*4
        spec = controlled_packet(definition(30))
        for name in ("choices", "available"):
            spec["checks"]["presentation/release-1."+name] = "empty"
        spec["checks"]["state/release-1.marker"] = "none"
        observed = self.comparison(30, spec)(s)
        self.assertFalse(observed["matched"])
        self.assertIn("state/release-1.choices", observed["unproven"])
        self.assertEqual(observed["values"]["state/release-1"]["inspection"], "unknown")

    def test_candidate_empty_hint_is_not_an_alert_or_a_diagnostic(self):
        s, frames = controlled_stream(30)
        frame = frames["issued"]
        text = "No active matched members for this department"
        signals = frame["signals"]
        signals["following"] = [None, True, text]
        notice(frame)
        def checks():
            s.reanchor()
            return read(s)["checks"]
        self.assertTrue(checks()["presentation/issued.empty-hint"])
        self.assertFalse(checks()["state/issued.error"])
        self.assertFalse(checks()["state/issued.diagnostic"])
        frame["surfaces"][-1][2] = False
        signals["details"][-1][9][2] = [False]*4
        self.assertIsNone(checks()["presentation/issued.empty-hint"])
        signals["alerts"].append(signals["following"])
        signals["details"][-1][1] = "alert"
        frame["errors"].append(text)
        signals["following"] = None
        self.assertFalse(checks()["presentation/issued.empty-hint"])

    def test_empty_hint_is_measured_separately_from_loading_and_failures(self):
        s, frames = controlled_stream(14, waiting=False)
        frame = frames["issued"]
        loading_frame(frame, visible=False)
        key = ui.PICKER+"empty"
        frame["signals"]["messages"].append([key, True, "No departments in the latest directory snapshot."])
        frame["signals"]["message_nodes"].append(["P", True])
        frame["signals"]["empty"] = [1]
        frame["signals"]["hints"].append(len(frame["boxes"]))
        box = [key, False, 4, 25, 200, 38]
        clip = ["list", "0", "0", 320, 100, "auto", "auto", [0, 0, 320, 160]]
        frame["signals"]["details"].append([key, None, None, None, None, 200, 200, 38, 38,
                                             geometry(box, clips=[clip])])
        frame["boxes"].append(box)
        frame["surfaces"].append([key, "visible", True, None])
        list_tree(frame, [("menu", None), ("list", "menu"), ("h0", "list"), (0, "list")])
        s.reanchor()
        checks = read(s)["checks"]
        self.assertTrue(checks["state/issued.empty-hint"])
        self.assertFalse(checks["state/issued.error"])
        self.assertFalse(checks["state/issued.loading"])
        frame["surfaces"][-1][2] = False
        frame["signals"]["details"][-1][9][2] = [False]*4
        s.reanchor()
        checks = read(s)["checks"]
        for key in ("state/issued.empty-hint", "window/empty", "change/release-0.same-empty",
                    "window/obsolete.unaffected"):
            self.assertIsNone(checks[key])
        frame["signals"]["empty"] = []
        s.reanchor()
        with self.assertRaises(Blocked):
            read(s)

    def test_scoped_program_keeps_each_issued_and_release_sample_without_forcing_geometry(self):
        source, refs = sample.encode(sample.documents())
        inputs = dict(originals=source, references_by_name=refs)
        plan = directory.read_actions(**inputs)
        packets, count = [], 0
        for d in plan["definitions"]:
            p = d["parameters"]
            if p["number"] in scenarios.SERIES:
                schema = business.predicates_for(definition=d)
                scope = controlled_packet(d, compare_hits=False)["record_only"]
                for point in p["states"]:
                    count += 1
                    core = {k for k in schema["checks"] if k.startswith("state/"+point+".")}
                    self.assertEqual({k.split(".")[-1] for k in core}, {
                        "target", "approver", "no-selection", "error", "diagnostic", "choices", "marker"})
                    self.assertFalse(core.intersection(schema["recordable"]))
                    name = "presentation/"+point+".choices"
                    self.assertIn(["dom/"+point+".choices", name], schema["coverage"])
                    self.assertIn("presentation/"+point+".available", scope["relations"])
                    with self.assertRaisesRegex(Blocked, "invalid-record-only"):
                        business.retained(schema, dict(scope, relations=sorted([*scope["relations"], name])))
            packets.append(controlled_packet(d, compare_hits=False) if p["number"] in scenarios.BROWSE or
                           p["number"] in scenarios.SERIES else synthetic_packet(d))
        red = deepcopy(packets[1])
        red["checks"]["entry.clicked"] = "legacy"
        result = business.compile_predicates(**inputs, candidate=packets, red=red)
        self.assertEqual([row["stable_id"] for row in result["steps"]],
                         [d["stable_id"] for d in plan["definitions"]])
        self.assertEqual((len(result["steps"]), len(scenarios.SERIES), count), (216, 180, 702))
        self.assertEqual([sum(row["kind"] == kind for row in plan["listing"])
                          for kind in ("item", "race-state", "aux")], [210, 702, 6])
        self.assertIsNone(plan["observed"])
        rows, binding, _ = sample.sample()
        program = directory.bind(binding, rows)
        oracle = dict(selection=result["selection"], cases=[dict(steps=result["steps"])],
                      red=dict(defect=result["defect"]), inspector=fingerprint("synthetic-inspector"))
        scopes = business.freeze_selection(oracle, program)
        frozen = dict(directory=program, inspector=oracle["inspector"], retention=scopes)
        business.verify_scopes(frozen)
        for number, name in ((13, "window/latest.applied"), (30, "presentation/issued.choices"),
                             (39, "state/release-1.approver")):
            with self.subTest(number=number):
                idx = number - 1
                forged = deepcopy(oracle)
                row = forged["selection"]["steps"][idx]
                row["record_only"]["relations"] = sorted([*scopes[idx]["relations"], name])
                forged["cases"][0]["steps"][idx]["expect"] = fingerprint(row)
                with self.assertRaisesRegex(Blocked, "invalid-record-only"):
                    business.freeze_selection(forged, program)
                moved = deepcopy(frozen)
                moved["retention"][idx] = row["record_only"]
                with self.assertRaisesRegex(Blocked, "invalid-record-only"):
                    business.verify_scopes(moved)

    def comparison(self, n, spec=None):
        d = definition(n)
        if spec is None:
            spec = controlled_packet(d)
        frozen = business.expectation(definition=d, predicates=spec)

        def compare(s):
            s.reanchor()
            return business.judge(definition=d, predicates=spec, frozen=frozen, raw=raw(s.rows),
                                  key=s.key, result=s.result, site=s.site)
        return compare

    def test_all_browse_orders_can_bind_the_window_instead_of_both_render_ticks(self):
        for n in scenarios.BROWSE:
            with self.subTest(n=n):
                d = definition(n)
                schema = business.predicates_for(definition=d)
                spec = controlled_packet(d)
                held = set(spec["record_only"]["relations"])
                self.assertTrue(all(k in held for k in schema["checks"]
                                    if k.startswith(("state/release-", "change/release-"))))
                self.assertEqual([set(g)-held for g in schema["coverage"]], [{"window/latest.applied"}]*2)
                for key in ("window/latest.applied", "window/obsolete.unaffected", "window/latest.visible"):
                    with self.assertRaises(Blocked):
                        business.expectation(definition=d, predicates=retain(synthetic_packet(d), *held, key))
                compare = self.comparison(n, spec)
                s, frames = controlled_stream(n)
                first = compare(s)
                self.assertTrue(first["matched"], first["differences"])
                # An unconstrained intermediate frame can be genuinely different.
                for frame in frames.values():
                    frame["pager"] = "anonymous page"
                again = compare(s)
                self.assertTrue(again["matched"])
                self.assertEqual(first["actual"], again["actual"])
                self.assertNotEqual(first["events"], again["events"])
                self.assertEqual(set(again["recorded"]), held)
                if s.p["order"][-1] == 1:
                    # Latest receipt (last here) need not already be painted.
                    latest = frames["release-1"]
                    for rows in (latest["boxes"], latest["surfaces"], latest["options"],
                                 latest["signals"]["options"], latest["signals"]["details"]):
                        rows.clear()
                    deferred = compare(s)
                    self.assertTrue(deferred["matched"])
                    self.assertFalse(deferred["recorded"]["state/release-1.target"])
                del frames["release-"+str(s.p["order"][0])]["signals"]["loading"]
                with self.assertRaises(Blocked):
                    compare(s)

    def test_browse_window_catches_transient_regression_even_with_a_correct_final_frame(self):
        for n, point, change in ((13, "release-0", "query"), (14, "release-0", "loading"),
                                  (15, "release-0", "error"), (16, "release-0", "pager"),
                                  (17, "release-0", "page"), (18, "release-0", "disabled"),
                                  (19, "settled", "loading"), (20, "view:issue-1", "page"),
                                  (14, "issued", "early"), (13, "pending-1", "mixed"),
                                  (16, "release-0", "panel"), (19, "release-0", "panel"),
                                  (18, "settled", "withdrawn"), (20, "view:deliver", "withdrawn")):
            with self.subTest(n=n, point=point, change=change):
                compare = self.comparison(n)
                s, frames = controlled_stream(n, waiting=change != "loading")
                f = frames[point]
                if change == "loading":
                    loading_frame(f)
                elif change == "error":
                    f["signals"]["alerts"].append([None, True, "Isolated controlled failure"])
                    f["errors"].append("Isolated controlled failure")
                    notice(f, role="alert")
                elif change == "panel":
                    key = ui.PICKER+"error"
                    f["errorText"] = "another failure"
                    f["boxes"].append([key, False, 0, 0, 40, 50])
                    f["surfaces"].append([key, "visible", True, None])
                    f["signals"]["details"].append([key, None, None, None, None, 40, 40, 50, 50, geometry(f["boxes"][-1])])
                elif change in ("early", "page", "mixed"):
                    departments(s, f, {"early": [999], "page": [37], "mixed": [3, 999]}[change])
                elif change == "withdrawn":
                    for rows in (f["boxes"], f["surfaces"], f["options"], f["signals"]["options"],
                                 f["signals"]["details"]):
                        rows.clear()
                elif change == "disabled":
                    for frame in frames.values():
                        frame["pager"] = ""  # Hold the container constant. Change only the next button.
                    f["disabled"] = True
                else:
                    f[change] = "another value"
                if change in ("early", "panel") and f["signals"]["loading"]:
                    # SNAPSHOT lists named controls before the anonymous loading paragraph.
                    slot, = f["signals"]["hints"]
                    for lines in (f["boxes"], f["surfaces"], f["signals"]["details"]):
                        lines.append(lines.pop(slot))
                    f["signals"]["hints"][0] = len(f["boxes"])-1
                if f["signals"]["list"]:
                    list_page(f)
                verdict = compare(s)
                self.assertFalse(verdict["matched"])
                self.assertTrue(any(k.startswith("window/") for k in verdict["differences"]))
                self.assertEqual("window/latest.visible" in verdict["differences"], point == "view:deliver")
                if change in ("early", "mixed"):
                    self.assertIn("window/latest.applied", verdict["differences"])
                    self.assertIn("window/obsolete.unaffected", verdict["differences"])

    def test_unexposed_members_never_supply_a_displayed_marker_or_replace_missing_evidence(self):
        d = definition(30)
        spec = controlled_packet(d)
        point = "release-1"
        for name in ("choices", "available"):
            spec["checks"]["presentation/"+point+"."+name] = "empty"
        # Current service marker, but no displayed marker, must be explicitly bound.
        shown = self.comparison(30, deepcopy(spec))
        spec["checks"]["state/"+point+".marker"] = "none"
        closed = self.comparison(30, spec)
        s, frames = controlled_stream(30)
        f = frames[point]
        f["surfaces"][1][1:3] = ["hidden", False]
        f["signals"]["members"][0][1] = False
        self.assertEqual(shown(s)["differences"], ["state/release-1.marker"])
        self.assertTrue(closed(s)["matched"])
        f["signals"]["members"].clear()
        with self.assertRaises(Blocked):
            closed(s)

    def test_bound_member_sets_are_distinct_without_hiding_a_stale_display(self):
        for n in (30, 39, 48):
            with self.subTest(n=n):
                d = definition(n)
                checked = controlled_packet(d)
                complete = retain(synthetic_packet(d), *(name for name in checked["record_only"]["relations"]
                                  if not name.startswith("dom/")))
                complete["checks"].update(checked["checks"])
                compare, strict = self.comparison(n, checked), self.comparison(n, complete)
                s, frames = controlled_stream(n)
                self.assertTrue(strict(s)["matched"])
                before = compare(s)
                self.assertTrue(before["matched"])
                i = s.p["order"][-1]
                point = "release-"+str(i)
                frame = frames[point]
                member(s, frame, 1, 1, hidden=True)
                retained = compare(s)
                self.assertTrue(retained["matched"])
                self.assertEqual(retained["actual"], before["actual"])
                self.assertNotEqual(retained["projection"], before["projection"])
                key = "dom/"+point+".choices"
                self.assertEqual(retained["recorded"][key], "other")
                self.assertFalse(retained["recorded"]["change/settled.same-members"])
                self.assertTrue(retained["recorded"]["change/settled.same-visible"])
                self.assertTrue(retained["recorded"]["change/settled.same-available"])
                self.assertEqual(strict(s)["differences"], [key])
                member(s, frame, 1, 1)
                frame["surfaces"][-1][2] = False
                # The exposed stale row is a separate rendered element,
                # even when the same person is in the current generation.
                row = frame["boxes"][-1]
                if any(b[2:] == row[2:] for b in frame["boxes"][:-1]):
                    with self.assertRaisesRegex(Blocked, "conflicting-directory-hit"):
                        compare(s)
                row[3] = max(b[3]+b[5] for b in frame["boxes"][:-1])
                frame["signals"]["details"][-1][9] = geometry(row)
                exposed = compare(s)
                self.assertFalse(exposed["matched"])
                self.assertFalse(exposed["checks"]["state/"+point+".choices"])
                self.assertIn("state/"+point+".marker", exposed["differences"])
                self.assertEqual(exposed["checks"]["presentation/"+point+".available"], "current")

    def test_dormant_marker_needs_an_actual_delivery_to_its_owner(self):
        for n, person, point in ((39, 1, "release-1"), (30, 3, "release-1"), (30, 1, "issued")):
            with self.subTest(n=n, person=person, point=point):
                compare = self.comparison(n, controlled_packet(definition(n), compare_hits=False))
                s, frames = controlled_stream(n)
                member(s, frames[point], 1, person, hidden=True)
                self.assertEqual(compare(s)["differences"], ["state/"+point+".choices"])

    def test_displayed_subsets_are_typed_and_bound_to_the_current_people_and_generation(self):
        d = definition(48)
        spec = controlled_packet(d)
        spec["checks"]["presentation/release-2.available"] = "peer"
        compare = self.comparison(48, spec)
        s, frames = controlled_stream(48)
        f = frames["release-2"]
        f["surfaces"][1][2] = False
        observed = compare(s)
        self.assertTrue(observed["matched"], observed["differences"])
        self.assertEqual(observed["checks"]["presentation/release-2.choices"], "current")
        self.assertEqual(observed["recorded"]["dom/release-2.choices"], "current")
        self.assertFalse(observed["recorded"]["change/settled.same-available"])
        self.assertTrue(observed["recorded"]["change/settled.same-visible"])
        f["surfaces"][1][2] = True
        f["boxes"][2][1] = True
        self.assertEqual(compare(s)["differences"], ["presentation/release-2.available"])
        f["boxes"][2][1] = False
        for line in (f["boxes"][2], f["surfaces"][2], f["signals"]["details"][2],
                     f["signals"]["members"][1]):
            line[0] = ui.APPROVER+"option-02"
        self.assertIn("state/release-2.choices", compare(s)["differences"])

    def test_picker_and_row_require_their_own_hits_and_names(self):
        for n in (30, 39):
            compare = self.comparison(n)
            for issue in ("picker", "row", "both", "disabled", "zero", "outside", "foreign", "duplicate"):
                with self.subTest(n=n, issue=issue):
                    s, frames = controlled_stream(n)
                    f = frames["release-1"]
                    if issue in ("picker", "both"):
                        f["surfaces"][0][2] = False
                    if issue in ("row", "both"):
                        f["surfaces"][1][2] = False
                    if issue == "disabled":
                        f["boxes"][0][1] = True
                        f["signals"]["approver"][1] = False
                    if issue == "zero":
                        f["boxes"][0][4] = 0
                    if issue == "outside":
                        f["boxes"][0][2] = f["width"]
                    if issue in ("zero", "outside"):
                        f["surfaces"][0][2] = False
                        f["signals"]["details"][0][9] = geometry(f["boxes"][0], probes=[])
                    if issue == "foreign":
                        f["surfaces"][0][0] = f["surfaces"][1][0]
                    if issue == "duplicate":
                        for rows in (f["boxes"], f["surfaces"], f["signals"]["details"]):
                            rows.append(rows[0][:])
                    if issue in ("foreign", "duplicate"):
                        with self.assertRaises(Blocked):
                            compare(s)
                        continue
                    judged = compare(s)
                    key = "presentation/release-1."
                    self.assertFalse(judged["matched"])
                    self.assertEqual(judged["checks"][key+"choices"], "current")
                    self.assertEqual(judged["checks"][key+"available"], "empty")
                    self.assertEqual([c[4] for c in judged["values"]["state/release-1"]["controls"]],
                                     [r[2] for r in f["surfaces"]])

    def test_geometry_can_be_recorded_without_exempting_display_controls_or_evidence(self):
        for n in (30, 39):
            d = definition(n)
            packet = controlled_packet(d, compare_hits=False)
            compare = self.comparison(n, packet)
            name = "presentation/release-1."
            for issue in ("picker", "row", "disabled", "hidden", "wrong-name", "no-hit"):
                with self.subTest(n=n, issue=issue):
                    s, frames = controlled_stream(n)
                    first = compare(s)
                    self.assertTrue(first["matched"])
                    f = frames["release-1"]
                    if issue in ("picker", "row"):
                        f["surfaces"][int(issue == "row")][2] = False
                    elif issue == "disabled":
                        f["signals"]["approver"][1] = False
                        f["boxes"][0][1] = True
                    elif issue == "hidden":
                        f["surfaces"][1][1:3] = ["hidden", False]
                        f["signals"]["members"][0][1] = False
                    else:
                        if issue == "wrong-name":
                            f["surfaces"][0][0] = f["surfaces"][1][0]
                        else:
                            f["surfaces"][0][2] = None
                        with self.assertRaises(Blocked):
                            compare(s)
                        continue
                    after = compare(s)
                    self.assertEqual(first["recorded"][name+"available"], "current")
                    self.assertEqual(after["recorded"][name+"available"], "empty")
                    self.assertNotEqual(first["projection"], after["projection"])
                    if issue in ("picker", "row"):
                        self.assertTrue(after["matched"])
                        self.assertEqual(first["actual"], after["actual"])
                    elif issue == "disabled":
                        self.assertIn("state/release-1.approver", after["differences"])
                    else:
                        self.assertIn(name+"choices", after["differences"])
            scoped = packet["record_only"]
            missing = [k for k in scoped["relations"] if k != name+"available"] + [name+"choices"]
            with self.assertRaisesRegex(Blocked, "invalid-record-only"):
                business.retained(business.predicates_for(definition=d), dict(scoped, relations=sorted(missing)))

    def test_projection_owns_each_scope_even_when_callers_share_lists(self):
        rows, bundle, _ = sample.sample()
        inputs = dict(originals={k: v.encode() for k, v in bundle["originals"].items()},
                      references_by_name=bundle["references"])
        ds = directory.read_actions(**inputs)["definitions"]
        projected = directory.bind(bundle, rows)
        packets = [synthetic_packet(d) for d in ds]
        packets[1] = retain(synthetic_entry(), "entry.expanded")
        red = dict(packets[1], checks={**packets[1]["checks"], "entry.clicked": "legacy"})
        for i in (2, 3):
            packets[i] = retain(packets[i], "view/0:open.open")
        packets[3]["record_only"]["relations"] = packets[2]["record_only"]["relations"]
        before = canonical([packets, red])
        frozen = business.compile_predicates(**inputs, candidate=packets, red=red)
        again = business.compile_predicates(**inputs, candidate=packets, red=red)
        self.assertEqual(canonical([packets, red]), before)
        snapshot = canonical(frozen)

        def reopen():
            oracle = dict(inspector=fingerprint("synthetic-inspector"), selection=frozen["selection"],
                          cases=[dict(steps=frozen["steps"])], red=dict(defect=frozen["defect"]))
            return business.freeze_selection(oracle, projected)

        scopes = reopen()
        packets[1]["record_only"]["basis"] = fingerprint("replacement")
        red["record_only"]["relations"].append("entry.single")
        packets[2]["record_only"]["relations"].clear()
        self.assertEqual(snapshot, canonical(frozen))
        self.assertEqual(scopes, reopen())
        scopes[1]["candidate"]["relations"].clear()
        self.assertEqual(scopes[1]["red"]["relations"], ["entry.expanded"])
        self.assertEqual(snapshot, canonical(frozen))
        self.assertNotEqual(scopes[1], reopen()[1])
        original_inputs = canonical([packets, red])
        copies = frozen["selection"]["steps"]
        copies[1]["record_only"]["relations"].clear()
        self.assertEqual(frozen["selection"]["red"]["record_only"]["relations"], ["entry.expanded"])
        copies[1]["checks"].clear()
        self.assertIn("entry.clicked", frozen["selection"]["red"]["checks"])
        copies[2]["record_only"]["relations"].clear()
        self.assertEqual(copies[3]["record_only"]["relations"], ["view/0:open.open"])
        self.assertEqual(original_inputs, canonical([packets, red]))
        self.assertEqual(snapshot, canonical(again))
        with self.assertRaisesRegex(Blocked, "wrong-business-commitment"):
            reopen()

    def test_recomputed_scope_does_not_alias_signed_inputs_or_another_inspection(self):
        d, s = definition(2), Stream(2)
        spec = retain(synthetic_entry(), "entry.expanded")
        frozen = business.expectation(definition=d, predicates=spec)
        args = dict(definition=d, predicates=spec, frozen=frozen, raw=raw(s.rows), key=s.key,
                    result=s.result, site=s.site)
        a1, a2 = business.judge(**args), business.judge(**args)
        self.assertEqual(a1, a2)
        a1["record_only"]["relations"].clear()
        self.assertEqual(a2, business.judge(**args))
        spec["record_only"]["basis"] = fingerprint("late")
        self.assertEqual(a2["record_only"]["basis"], fingerprint("synthetic-basis"))
        with self.assertRaisesRegex(Blocked, "changed-business-predicates"):
            business.judge(**args)

    def test_static_program_requires_all_bound_predicates_and_a_distinct_red(self):
        originals, refs = sample.encode(sample.documents())
        inputs = dict(originals=originals, references_by_name=refs)
        plan = directory.read_actions(**inputs)
        # Structural round trip only. These synthetic packets are never used as acceptance answers.
        specs = [synthetic_packet(d) for d in plan["definitions"]]
        red = deepcopy(specs[1])
        red["checks"]["entry.clicked"] = "legacy"
        compiled = business.compile_predicates(**inputs, candidate=specs, red=red)
        self.assertEqual(compiled["program"], plan["program"])
        self.assertEqual([s["stable_id"] for s in compiled["steps"]], [d["stable_id"] for d in plan["definitions"]])
        self.assertEqual(len(set(row["expect"] for row in compiled["steps"])), 216)
        for moved in (specs[:-1], [specs[-1], *specs[1:]], [specs[1], specs[0], *specs[2:]]):
            with self.assertRaises(Blocked):
                business.compile_predicates(**inputs, candidate=moved, red=red)
        with self.assertRaises(Blocked):
            business.compile_predicates(**inputs, candidate=specs, red=specs[1])
        green = retain(specs[1], "entry.expanded")
        pair = [specs[0], green, *specs[2:]]
        different = business.compile_predicates(**inputs, candidate=pair, red=red)
        self.assertIsNone(different["selection"]["red"]["record_only"])
        with self.assertRaisesRegex(Blocked, "indistinguishable-business-baseline"):
            business.compile_predicates(**inputs, candidate=pair, red=specs[1])
        old = retain(red, "entry.expanded")
        checked = business.compile_predicates(**inputs, candidate=pair, red=old)
        self.assertEqual(checked["selection"]["steps"][1]["record_only"], green["record_only"])
        self.assertNotEqual(checked["steps"][1]["expect"], checked["defect"])
        old["record_only"]["basis"] = fingerprint("other-before-run")
        checked = business.compile_predicates(**inputs, candidate=pair, red=old)
        self.assertEqual(checked["selection"]["red"]["record_only"], old["record_only"])
        identical = dict(old, checks=green["checks"])
        with self.assertRaisesRegex(Blocked, "indistinguishable-business-baseline"):
            business.compile_predicates(**inputs, candidate=pair, red=identical)
        old["record_only"]["inspector"] = fingerprint("other-inspector")
        with self.assertRaisesRegex(Blocked, "mixed-business-inspector"):
            business.compile_predicates(**inputs, candidate=pair, red=old)
        old = retain(red, "entry.expanded")
        pair[2] = retain(pair[2], "view/0:open.open")
        pair[2]["record_only"]["inspector"] = fingerprint("second-person")
        with self.assertRaisesRegex(Blocked, "mixed-business-inspector"):
            business.compile_predicates(**inputs, candidate=pair, red=old)
        for name in ("generation/2.upstream", "state/release-1.marker", "state/pending-0.approver"):
            changed = deepcopy(specs[29])
            changed["checks"]["unrelated"] = changed["checks"].pop(name)
            with self.assertRaises(Blocked):
                business.expectation(definition=plan["definitions"][29], predicates=changed)

    def test_precommitted_predicates_ignore_noise_but_reject_substitution(self):
        d, spec = definition(2), synthetic_entry()
        frozen = business.expectation(definition=d, predicates=spec)
        s = Stream(2)

        def judge(p=spec):
            return business.judge(definition=d, predicates=p, frozen=frozen, raw=raw(s.rows),
                                  key=s.key, result=s.result, site=s.site)

        original = judge()
        self.assertTrue(original["matched"])
        first = s.row("view")["state"]
        first.update(focused_tag="DIV", label="translated placeholder")
        s.row("dom")["target"] = ui.TRIGGER+"-label"
        s.reanchor()
        second = judge()
        self.assertEqual(original["actual"], second["actual"])
        self.assertNotEqual(original["vector"], second["vector"])
        self.assertNotEqual(original["projection"], second["projection"])
        first["section"] = 0
        s.reanchor()
        mismatch = judge()
        self.assertFalse(mismatch["matched"])
        self.assertEqual(mismatch["differences"], ["entry.attached"])
        self.assertEqual(mismatch, judge())
        changed = deepcopy(spec)
        changed["checks"]["entry.after"] = "none"
        with self.assertRaisesRegex(Blocked, "changed-business-predicates"):
            judge(changed)
        del first["signals"]["details"]
        s.reanchor()
        with self.assertRaises(Blocked):
            judge()

    def test_signed_scope_is_exact_nonempty_and_never_a_default_or_wildcard(self):
        d = definition(2)
        packet = retain(synthetic_entry(), "entry.expanded")
        scope = packet["record_only"]
        business.expectation(definition=d, predicates=packet)
        for change in (dict(relations=[]), dict(relations=["*"]), dict(relations=["entry.clicked"]),
                       dict(relations=["entry.expanded"]*2), dict(binding=fingerprint("other")),
                       dict(relations=["entry.single", "entry.expanded"]), dict(basis=""),
                       dict(basis=sha256(b"")), dict(basis=fingerprint({})), dict(inspector=""),
                       dict(reason="unknown"), dict(basis=scope["binding"])):
            with self.subTest(change=change), self.assertRaises(Blocked):
                business.expectation(definition=d, predicates=dict(packet, record_only=dict(scope, **change)))
        for bad in (dict(packet, record_only=None), dict(packet, checks={}),
                    dict(packet, checks=synthetic_entry()["checks"]),
                    dict(packet, checks=dict(packet["checks"], principal=None))):
            with self.assertRaises(Blocked):
                business.expectation(definition=d, predicates=bad)
        for n in (27, 28, 213, 214, 215, 216):
            d = definition(n)
            catalog = business.predicates_for(definition=d)
            for group in catalog["coverage"]:
                self.assertTrue(group)
                with self.subTest(n=n), self.assertRaises(Blocked):
                    business.expectation(definition=d, predicates=retain(synthetic_packet(d), *group))

    def test_approved_record_only_reads_every_reply_and_still_rejects_missing_evidence(self):
        class Repeated(Stream):
            def perform(self, step):
                super().perform(step)
                if step == "trigger":
                    self.exchange(a.lookup())

        d = definition(2)
        spec = retain(synthetic_entry(), "entry.single", "entry.expanded")
        frozen = business.expectation(definition=d, predicates=spec)

        def judge(s, packet=spec):
            return business.judge(definition=d, predicates=packet, frozen=frozen, raw=raw(s.rows),
                                  key=s.key, result=s.result, site=s.site)

        single, double = Stream(2), Repeated(2)
        first, second = judge(single), judge(double)
        self.assertTrue(first["matched"] and second["matched"])
        self.assertNotEqual(first["events"], second["events"])
        self.assertTrue(first["recorded"]["entry.single"])
        self.assertFalse(second["recorded"]["entry.single"])
        self.assertNotEqual(read(single)["actual"], read(double)["actual"])
        with self.assertRaisesRegex(Blocked, "changed-business-predicates"):
            judge(double, synthetic_entry())
        extra = [r for r in double.rows if r.get("path") == a.OPTIONS and r["event"] == "service"][-1]
        extra["query"] = a.lookup(page=2).split("?")[1]
        double.trace[-1]["query"] = parse_qs(extra["query"])
        double.reanchor()
        self.assertEqual(judge(double)["differences"], ["entry.after"])
        del double.row("view")["state"]["open"]
        double.reanchor()
        with self.assertRaises(Blocked):
            judge(double)

    def test_scopes_cannot_replace_generations_observed_states_or_save_reads(self):
        for n, name in ((30, "generation/2.arrival"), (30, "state/issued.target"),
                        (30, "state/release-0.marker"), (11, "cold.resolved"), (24, "deny/options"),
                        (210, "save.put"), (210, "save.direct"), (210, "save.stored"), (210, "save.refresh")):
            d = definition(n)
            packet = synthetic_packet(d)
            self.assertIn(name, packet["checks"])
            with self.subTest(n=n, name=name), self.assertRaises(Blocked):
                business.expectation(definition=d, predicates=retain(packet, name))
        d = definition(30)
        spec = retain(synthetic_packet(d), "state/pending-0.approver", "state/settled.error")
        business.expectation(definition=d, predicates=spec)
        stream = Stream(30)
        args = dict(definition=d, key=stream.key, result=stream.result, site=stream.site,
                    record_only=spec["record_only"])
        proof = business.recompute(**args, raw=raw(stream.rows))
        self.assertEqual(set(proof["recorded"]), set(spec["record_only"]["relations"]))
        frame = next(r for r in stream.rows if r.get("point") == "pending-0")
        del frame["state"]["signals"]["details"]
        stream.reanchor()
        with self.assertRaises(Blocked):
            business.recompute(**args, raw=raw(stream.rows))

    def test_browse_and_retry_intermediates_have_their_own_precommitted_coverage(self):
        for n in (*scenarios.BROWSE, 23):
            d = definition(n)
            catalog = business.predicates_for(definition=d)
            packet = synthetic_packet(d)
            with self.subTest(n=n):
                issued = [k for k in catalog["checks"] if k.startswith("state/issued.")]
                self.assertTrue(issued)
                first = "state/release-"+str(d["parameters"]["order"][0])
                self.assertTrue(any(k.startswith(first+".") for k in catalog["coverage"][0]))
                selected = retain(packet, *issued, first+".next-disabled")
                business.expectation(definition=d, predicates=selected)
                for group in catalog["coverage"]:
                    with self.assertRaisesRegex(Blocked, "invalid-record-only"):
                        business.expectation(definition=d, predicates=retain(packet, *group))
                for mandatory in ("generation/1.arrival", "generation/1.upstream"):
                    with self.assertRaises(Blocked):
                        business.expectation(definition=d, predicates=retain(packet, mandatory))
        for n in (30, 209):
            d = definition(n)
            catalog = business.predicates_for(definition=d)
            for point in d["parameters"]["states"]:
                names = [k for k in catalog["checks"] if k.startswith("state/"+point+".")]
                self.assertTrue(names and not set(names).intersection(catalog["recordable"]))

    def test_recorded_retry_frame_is_recomputed_and_never_replaces_delivery(self):
        d, s = definition(23), Stream(23)
        name = "state/issued.next-disabled"
        change = "change/release-0.same-disabled"
        scope = retain(synthetic_packet(d), name, change)["record_only"]

        def measure(retention=scope):
            s.reanchor()
            return business.recompute(definition=d, record_only=retention, raw=raw(s.rows), key=s.key,
                                      result=s.result, site=s.site)

        before = measure()
        issued = next(r["state"] for r in s.rows if r.get("point") == "issued")
        issued.update(disabled=False, pager="")
        present = measure()
        self.assertNotEqual(before["actual"], present["actual"])
        self.assertTrue(present["checks"]["state/issued.next-present"])
        next(r["state"] for r in s.rows if r.get("point") == "release-0").update(disabled=False, pager="")
        before = measure()
        single = retain(synthetic_packet(d), name)["record_only"]
        prior = measure(single)
        issued["disabled"] = True
        changed = measure()
        self.assertNotEqual(prior["actual"], measure(single)["actual"])
        self.assertEqual(before["actual"], changed["actual"])
        self.assertNotEqual(before["recorded"][name], changed["recorded"][name])
        self.assertNotEqual(before["recorded"][change], changed["recorded"][change])
        self.assertNotEqual(before["events"], changed["events"])
        self.assertTrue(changed["checks"]["generation/1.controlled-error"])
        self.assertTrue(changed["checks"]["view/5:retry.unheld"])
        s.row("delivery")["failed"] = True
        with self.assertRaises(Blocked):
            measure()

    def test_changes_follow_issued_and_arrival_order_with_a_separate_window(self):
        for n in (13, 14, 17, 18, 23):
            with self.subTest(n=n):
                s = Stream(n)
                frames = {e["point"]: e["state"] for e in s.rows if e["event"] == "state"}
                first = str(s.p["order"][0])
                loading_frame(frames["pending-0"])
                loading_frame(frames["issued"])
                loading_frame(frames["release-"+first], False)
                frames["release-"+first]["query"] = s.cat.name
                s.reanchor()
                checks = read(s)["checks"]
                self.assertEqual(checks["change/issue-0.loading"], "off-on")
                self.assertEqual(checks["change/release-"+first+".loading"], "on-off")
                self.assertTrue(checks["window/loading"])
                self.assertTrue(checks["window/held-0.loading"])
                self.assertFalse(checks["state/settled.loading"])
                if n != 23:
                    last = str(s.p["order"][1])
                    key = "change/release-"+last+".same-query"
                    frames["release-"+last]["query"] = s.cat.name
                    s.reanchor()
                    self.assertTrue(read(s)["checks"][key])
                    frames["release-"+last]["query"] = s.cat.label(101)
                    s.reanchor()
                    self.assertFalse(read(s)["checks"][key])
                else:
                    self.assertTrue(checks["view/5:retry.unheld"])
                    self.assertEqual(checks["change/retry.loading"], "off-off")
                del frames["issued"]["signals"]["loading"]
                s.reanchor()
                with self.assertRaises(Blocked):
                    read(s)

    def test_received_generations_and_dom_loading_have_distinct_sources(self):
        for n in (13, 14, 23, 30, 39, 209):
            with self.subTest(n=n):
                s = Stream(n)
                order = s.p["order"]
                issued = list(range(1, len(order)+1))
                if n in (13, 14):
                    loading_frame(next(e["state"] for e in s.rows if e.get("point") == "pending-0"))
                    s.reanchor()
                proof = read(s)
                values = proof["values"]
                self.assertEqual(values["state/issued"]["held"], issued)
                self.assertFalse(values["state/issued"]["loading"])
                if n in (13, 14):
                    self.assertTrue(proof["checks"]["window/held-0.loading"])
                    self.assertFalse(proof["checks"]["window/held-0.throughout-loading"])
                    self.assertFalse(proof["checks"]["window/held-1.loading"])
                raw_fields = business.observations_for(definition=definition(n), raw=raw(s.rows), key=s.key,
                                                       result=s.result, site=s.site)
                owners = {r["request"]: r["index"]+1 for r in s.rows if r["event"] == "upstream"}
                self.assertEqual(len(raw_fields["timeline"]), len(raw_fields["frames"]))
                for item, event in zip(raw_fields["timeline"], raw_fields["frames"]):
                    self.assertEqual(item["frame"], event["seq"])
                    for request, generation in item["held"]:
                        self.assertEqual(owners[request], generation)
                for index in order:
                    issued.remove(index+1)
                    self.assertEqual(values["state/release-"+str(index)]["held"], issued)
                self.assertEqual(values["state/settled"]["held"], [])

    def test_loading_needs_the_actual_list_message_and_not_an_unrelated_alert(self):
        s = Stream(13)
        frame = next(e["state"] for e in s.rows if e.get("point") == "issued")
        frame["signals"]["alerts"] = [[None, True, "Loading..."]]
        frame["errors"] = ["Loading..."]
        notice(frame, role="alert")
        loading_frame(s.row("view")["state"])
        s.reanchor()
        checks = read(s)["checks"]
        self.assertFalse(checks["window/loading"])
        self.assertTrue(checks["all-frames/loading"])
        self.assertFalse(checks["state/issued.next-present"])
        frame["signals"]["alerts"] = []
        frame["errors"] = []
        frame["signals"]["hints"].clear()
        for part in (frame["boxes"], frame["surfaces"], frame["signals"]["details"]):
            part.clear()
        loading_frame(frame)
        for bad in ([], [False], [-1], [1], [0, 0]):
            frame["signals"]["loading"] = bad
            s.reanchor()
            with self.subTest(bad=bad), self.assertRaisesRegex(Blocked, "wrong-directory-loading"):
                read(s)

    def test_stale_change_does_not_equate_different_unknown_labels(self):
        s = Stream(13)
        frames = {e["point"]: e["state"] for e in s.rows if e["event"] == "state"}
        frames["release-1"].update(query="unknown-before", pager="Page 2")
        frames["release-0"].update(query="unknown-after", pager="Group 2")
        s.reanchor()
        proof = read(s)
        self.assertEqual(proof["values"]["state/release-1"]["query"], proof["values"]["state/release-0"]["query"])
        self.assertFalse(proof["checks"]["change/release-0.same-query"])
        self.assertFalse(proof["checks"]["change/release-0.same-pager"])
        frames["release-0"].update(query="unknown-before", pager="Page 2")
        s.reanchor()
        checks = read(s)["checks"]
        self.assertTrue(checks["change/release-0.same-query"])
        self.assertTrue(checks["change/release-0.same-pager"])

    def test_member_dom_visibility_and_usability_are_not_interchangeable(self):
        for issue in ("usable", "hidden", "disabled", "covered", "picker-covered", "offscreen", "detached",
                      "different-id"):
            with self.subTest(issue=issue):
                s = Stream(25)
                frame = next(e["state"] for e in s.rows if e["event"] == "view" and e["name"] == "approver")
                member_frame(s, frame, shown=issue not in ("hidden", "detached"), hit=issue in ("usable", "picker-covered"),
                             disabled=issue == "disabled")
                if issue == "offscreen":
                    frame["boxes"][1][2] = frame["width"]
                    frame["signals"]["details"][1][9] = geometry(frame["boxes"][1], probes=[])
                elif issue == "picker-covered":
                    # Cover the selector's own centre, not the same point as the row.
                    frame["boxes"][1][3] += 42
                    frame["signals"]["details"][1][9] = geometry(frame["boxes"][1])
                    frame["surfaces"][0][2] = False
                elif issue == "detached":
                    frame["signals"]["members"][0][3] = None
                    frame["choices"].clear()
                    for lines in (frame["boxes"], frame["surfaces"], frame["signals"]["details"]):
                        lines.pop()
                elif issue == "different-id":
                    for line in (frame["boxes"][1], frame["surfaces"][1], frame["signals"]["details"][1],
                                 frame["signals"]["members"][0]):
                        line[0] = ui.APPROVER+"option-2"
                s.reanchor()
                proof = read(s)
                values = proof["values"]["view/3:approver"]
                self.assertEqual(len(values["members"]), 1)
                self.assertEqual(len(values["candidates"]), 1)
                self.assertIs(proof["checks"]["view/3:approver.choices"],
                              issue in ("usable", "disabled", "covered", "picker-covered"))
                self.assertIs(proof["checks"]["view/3:approver.available"], issue == "usable")

    def test_hidden_approver_generation_does_not_establish_visible_delivery(self):
        s = Stream(30)
        frame = next(e["state"] for e in s.rows if e.get("point") == "release-1")
        member_frame(s, frame, shown=False, hit=False, marker=s.cat.marker(30, 2)+" ")
        name = ui.APPROVER+"option-3"
        label = s.cat.marker(30, 2)+" Person "+s.cat.key+"b · "+s.cat.account("b")+"@example.com · Representative"
        for line in (frame["boxes"][1], frame["surfaces"][1], frame["signals"]["details"][1],
                     frame["signals"]["members"][0]):
            line[0] = name
        frame["selected"] = frame["choices"][0] = frame["fullChoices"][0] = frame["signals"]["members"][0][2] = label
        s.reanchor()
        before = read(s)["checks"]
        self.assertTrue(before["state/release-1.choices"])
        self.assertEqual(before["presentation/release-1.choices"], "empty")
        self.assertEqual(before["presentation/release-1.available"], "empty")
        frame["surfaces"][1][1:3] = ["visible", True]
        frame["signals"]["members"][0][1] = True
        s.reanchor()
        after = read(s)["checks"]
        self.assertEqual(after["presentation/release-1.choices"], "current")
        self.assertEqual(after["presentation/release-1.available"], "current")
        self.assertFalse(after["change/release-1.same-visible"])

    def test_member_index_text_and_visibility_must_reconcile_with_the_same_frame(self):
        for issue in ("absent", "label", "not-boxed", "name", "hidden", "wrong-index", "boolean", "duplicate"):
            with self.subTest(issue=issue):
                s = Stream(25)
                frame = next(e["state"] for e in s.rows if e["event"] == "view" and e["name"] == "approver")
                member_frame(s, frame)
                member = frame["signals"]["members"][0]
                if issue == "absent":
                    del frame["signals"]["members"]
                elif issue == "duplicate":
                    frame["signals"]["members"].append(member)
                    frame["fullChoices"].append(member[2])
                elif issue == "label":
                    frame["fullChoices"][0] = "unrelated"
                elif issue == "name":
                    member[0] = ui.APPROVER+"option-2"
                elif issue == "hidden":
                    member[1] = False
                else:
                    member[3] = {"not-boxed": None, "boolean": True, "wrong-index": 0}[issue]
                s.reanchor()
                with self.assertRaises(Blocked):
                    read(s)

    def test_scoped_get_count_never_exempts_ownership_source_or_semantics(self):
        d = definition(25)
        packet = retain(synthetic_packet(d), "option-count", "candidate-count")
        business.expectation(definition=d, predicates=packet)

        def measure(change):
            class Extra(Stream):
                def perform(self, step):
                    super().perform(step)
                    if step == "open" and change == "repeat":
                        self.exchange(a.lookup())
                    if step == "open" and change == "different":
                        self.exchange(a.lookup(page=2))
                    if step == "choose-999" and change == "mixed":
                        self.exchange(a.candidates(self.db["sources"][1], self.cat.target))
                    if step == "first" and change == "stray":
                        self.exchange(a.lookup())
            sample = Extra(25)
            return business.recompute(definition=d, record_only=packet["record_only"], raw=raw(sample.rows),
                                      key=sample.key, result=sample.result, site=sample.site)

        first, repeated = measure("single"), measure("repeat")
        self.assertEqual(first["actual"], repeated["actual"])
        self.assertTrue(first["recorded"]["option-count"])
        self.assertFalse(repeated["recorded"]["option-count"])
        for change in ("different", "stray"):
            self.assertFalse(measure(change)["checks"]["read-actions"])
        with self.assertRaisesRegex(Blocked, "wrong-directory-source"):
            measure("mixed")

    def test_nonessential_focus_tag_does_not_decide_a_cold_lookup(self):
        s = Stream(11)
        before = read(s)
        s.row("view")["state"]["focused_tag"] = "DIV"
        s.reanchor()
        after = read(s)
        self.assertEqual(before["actual"], after["actual"])
        self.assertNotEqual(before["vector"], after["vector"])

    def test_unrelated_page_error_and_focus_transitions_are_retained_only(self):
        class Extra(Stream):
            def perform(self, step):
                super().perform(step)
                if step == "wait-700":
                    self.emit("error", failure="page-error")
                    self.dom(None, "focusin")

        expected = business.expectation(definition=definition(2), predicates=synthetic_entry())
        sample = Extra(2)
        seen = read(sample)
        self.assertEqual(seen["actual"], expected)
        self.assertEqual(seen["values"]["page_errors"], 1)
        self.assertEqual(sample.rows[-1]["first_error"], sample.row("error")["seq"])
        self.assertNotEqual(seen["events"], read(Stream(2))["events"])

    def test_member_generation_and_visible_path_are_relations_not_coincidences(self):
        s = Stream(30)
        names = business.Symbols(s.cat, s.db, s.p)
        marker = s.cat.marker(30, 1)
        items = [dict(user_id=i, email=s.cat.account(tag)+"@example.com", representative=i == 1,
                      directory_member_external_id="member-"+s.cat.key+tag,
                      display_name=marker+" Person "+s.cat.key+tag)
                 for i, tag in enumerate(("a", "peer"), 1)]
        def reply():
            return names.reply(a.CANDIDATES, canonical(dict(code=200, data=dict(items=items))).decode(), status=200)

        self.assertTrue(business.rules.membership(reply(), 3, generation="G1"))
        self.assertFalse(business.rules.membership(reply(), 3, generation="G2"))
        self.assertFalse(business.rules.membership(reply(), 3, "B", "G1"))
        items[0]["user_id"] = 2
        self.assertFalse(business.rules.membership(reply(), 3, generation="G1"))
        frame = dict(options=[[ui.PICKER+"option-D3", True, ["P3", "D3"]],
                              [ui.PICKER+"option-D4", True, ["P4", "D4"]]],
                     option_layout=[[i, True, True, False, True] for i in (0, 1)])
        self.assertTrue(business.rules.offered(frame, [3, 4]))
        frame["options"][0][-1][0] = "P4"
        self.assertFalse(business.rules.offered(frame, [3, 4]))
        frame["option_layout"][0][1:] = [False]*4
        frame["options"][0] = [ui.PICKER+"option-D3", False, ["P3", "D3"]]
        self.assertFalse(business.rules.offered(frame, [3, 4]))

    def test_keyboard_needs_native_tab_focus_and_no_pointer_or_substitute_click(self):
        for n, change in ((213, "focus"), (215, "keydown"), (214, "pointer"), (216, "typing"),
                          (28, "click"), (213, "untrusted")):
            with self.subTest(n=n, change=change):
                s = Stream(n)
                events = [r for r in s.rows if r["event"] == "dom"]
                if change == "focus":
                    events[1]["target"] = ui.PICKER+"search"
                elif change == "keydown":
                    events[0]["key"] = "Enter"
                elif change == "untrusted":
                    events[1]["trusted"] = False
                elif change == "typing":
                    next(r for r in events if r["input_type"] == "keydown"
                         and r["target"] == ui.PICKER+"search")["input_type"] = "focusin"
                else:
                    events[1].update(input_type="pointerdown" if change == "pointer" else "click",
                                     pointer="mouse", detail=1 if change == "click" else None)
                s.reanchor()
                with self.assertRaises(Blocked):
                    read(s)

    def test_symbolic_values_preserve_full_paths_members_and_business_messages(self):
        s = Stream(22)
        names = business.Symbols(s.cat, s.db, s.p)
        self.assertEqual([names.value(s.cat.path(k)) for k in (3, 4, 101, 999)],
                         ["P3", "P4", "P101", "P999"])
        self.assertEqual(names.displayed(s.cat.path(4)+s.cat.dept(4)), ["P4", "D4"])
        self.assertEqual(names.displayed("Person "+s.cat.key+"a · "+s.cat.account("a")+"@example.com · Representative"),
                         ["person:rep", "email:rep", "representative"])
        self.assertEqual(names.displayed("Loading..."), ["loading"])
        self.assertEqual(names.displayed("No active matched members for this department"), ["no-candidates"])
        self.assertEqual(names.displayed("Failed to load departments."), ["load-error"])
        self.assertEqual(names.displayed("Isolated controlled failure"), ["controlled-error"])

    def test_reopen_entry_uses_the_runtime_from_the_right_read_only_phase(self):
        s = Stream(2)
        red = retain(synthetic_entry(), "entry.expanded")
        green = retain(synthetic_entry(), "entry.single")
        pair = dict(red=red["record_only"], candidate=green["record_only"])
        ctx = SimpleNamespace(site=dict(local=dict(name=s.site)),
                              plan=dict(freeze=dict(retention=[None, pair] + [None] * 214,
                                                    inspector=fingerprint("synthetic-inspector"),
                                                    directory=dict(mapping=[{}, dict(stable_id="example-2")],
                                                                   logical=["unit-1", "unit-2"]))))
        for phase, purpose, expected in (("provision", "comparison", red),
                                         ("inspect-restore", "comparison", red),
                                         ("inspect-promotion", "comparison", green),
                                         ("inspect-promotion", "site-read", green)):
            with self.subTest(purpose=purpose, phase=phase):
                runtime = dict(VERSION)
                data = {"read-response": s.result}
                if purpose == "comparison":
                    data["comparison-runtime"] = runtime
                def prior(effect):
                    self.assertEqual((purpose, effect), ("site-read", ["promote"]))
                    return {"site": dict(state=dict(runtime=runtime))}
                facts = SimpleNamespace(save=data.__setitem__, get=data.__getitem__, prior=prior, intent=dict(action=phase),
                                        raw=lambda key: {"read-events": raw(s.rows)}[key])
                args = (ctx, facts, s.probe, s.p, s.key)
                kwargs = dict(prefix="read-", purpose=purpose)
                original = business.confirmed(*args, collect=True, **kwargs)
                self.assertEqual(original, business.expectation(definition=definition(2), predicates=expected))
                self.assertEqual(business.confirmed(*args, **kwargs), original)
                if phase in ("provision", "inspect-restore"):
                    with self.assertRaisesRegex(Blocked, "wrong-comparison-phase"):
                        business.confirmed(*args, prefix="read-", purpose="site-read")
                if purpose == "comparison":
                    facts.intent["action"] = "inspect-promotion" if expected is red else "provision"
                    with self.assertRaisesRegex(Blocked, "changed-business-observation"):
                        business.confirmed(*args, **kwargs)
                    facts.intent["action"] = "measure"
                    with self.assertRaisesRegex(Blocked, "wrong-comparison-phase"):
                        business.confirmed(*args, **kwargs)
                    facts.intent["action"] = phase
                runtime["commit"] = "7"*40
                with self.assertRaisesRegex(Blocked, "wrong-directory-runtime"):
                    business.confirmed(*args, **kwargs)
                runtime.update(VERSION)
                data["read-business"]["actual"] = fingerprint("forged")
                with self.assertRaisesRegex(Blocked, "changed-business-observation"):
                    business.confirmed(*args, **kwargs)

    def test_all_auxiliary_signals_keep_raw_geometry_titles_and_focus_separate(self):
        for n in scenarios.AUXILIARY:
            with self.subTest(n=n):
                s = Stream(n)
                view = s.row("view")["state"]
                view.update(boxes=[[ui.TRIGGER, False, 5, 10, 120, 28]],
                            surfaces=[[ui.TRIGGER, "visible", True, None]],
                            focused=ui.TRIGGER, focused_tag="BUTTON", open="true")
                details = [ui.TRIGGER, "combobox", None, s.cat.path(3), "true", 120, 205, 28, 28, geometry(view["boxes"][0])]
                view["signals"].update(details=[details], list=[0, 23, 340, 340, 128, 530, "listbox"],
                                       list_owner=[ui.PICKER+"menu", "DIV"])
                list_page(view)
                s.reanchor()
                original = business.observations_for(definition=definition(n), raw=raw(s.rows), key=s.key,
                                                      result=s.result, site=s.site)
                self.assertTrue(any(e["trusted"] and "related" in e for e in original["dom"]))
                self.assertEqual(original["frames"][0]["state"], view)
                self.assertEqual(s.check()["supplement"], s.p["supplement"])
                self.assertEqual(s.check()["put"], 0)
                first = read(s)
                details[6] += 3
                view["signals"]["list"][1] += 2
                view["signals"]["page_ms"] += 20
                s.reanchor()
                self.assertEqual(read(s)["actual"], first["actual"])
                self.assertNotEqual(read(s)["vector"], first["vector"])
                details[3] = s.cat.path(4)
                s.reanchor()
                self.assertNotEqual(read(s)["actual"], first["actual"])
                details[2] = s.cat.path(3)
                s.reanchor()
                with self.assertRaises(Blocked):
                    read(s)
                details[2] = None
                s.reanchor()
                del s.row("dom")["related"]
                with self.assertRaises(Blocked):
                    read(s)

    def test_receipt_reconstruction_requires_the_body_and_never_imports_a_pass(self):
        s = Stream(2)
        raw_values = dict(definition=definition(2), key=s.key, result=s.result, site=s.site)
        report = business.observations_for(raw=raw(s.rows), **raw_values)
        for reply in report["replies"]:
            req = report["requests"][reply["request_index"]]["request"]
            self.assertEqual(req["seq"], reply["response"]["request"])
            self.assertEqual(req["seq"], reply["body"]["request"])
        del s.row("body")["body"]
        with self.assertRaises(Blocked):
            business.observations_for(raw=raw(s.rows), **raw_values)
        s = Stream(2)
        s.result["vector"]["passed"] = True
        s.rows[-1]["result"] = fingerprint(s.result)
        with self.assertRaises(Blocked):
            read(s)

    def test_four_save_reads_can_record_stale_results_but_not_change_scope(self):
        for kind in ("direct", "refresh", "stored", "other-member", "other-source"):
            with self.subTest(kind=kind):
                s = Stream(210)
                first = read(s)
                self.assertEqual(first["values"]["replace_all"], first["values"]["stored"])
                if kind in ("direct", "refresh"):
                    if kind == "direct":
                        rid = [r["seq"] for r in s.rows if r.get("path") == a.CONFIGS
                               and r.get("channel") == "api"][1]
                        reply = s.rows[rid]
                    else:
                        rid = [r for r in s.rows if r["event"] == "attached"][-1]["request"]
                        reply = next(r for r in s.rows if r["event"] == "body" and r["request"] == rid)
                    reply.update(a.body_fact(a.CONFIGS, canonical(settings(s.data()))))
                else:
                    for db in [r for r in s.rows if r["event"] == "database-response"][1:]:
                        d = decode(db["raw"].encode())
                        if kind == "stored":
                            d["rows"][-1][1] = d["all"][-2][2] = s.cat.target
                        elif kind == "other-member":
                            d["rows"][-1][2] = d["all"][-2][3] = 2
                        else:
                            d["all"][-1][-1] = False
                        db["raw"] = a.encode(d).decode()
                s.reanchor()
                if kind.startswith("other-"):
                    with self.assertRaises(Blocked):
                        read(s)
                else:
                    self.assertNotEqual(first["actual"], read(s)["actual"])
                    self.assertEqual(s.check()["put"], 1)

    def test_independent_entry_has_no_dependency_on_originals(self):
        d, spec = definition(2), synthetic_entry()
        expected = business.expectation(definition=d, predicates=spec)
        s = Stream(2)
        facts = read(s)
        self.assertEqual(facts["checks"], spec["checks"])
        self.assertEqual(facts["projection"], fingerprint(facts["values"]))
        self.assertEqual(facts["actual"], expected)
        self.assertEqual(facts["vector"], fingerprint(s.result["vector"]))
        self.assertEqual(facts["events"], sha256(raw(s.rows)))
        self.assertNotEqual(facts["actual"], facts["vector"])
        wrong = dict(d, stable_id="another")
        with self.assertRaises(Blocked):
            business.expectation(definition=wrong, predicates=spec)
        for bad in ({"passed": True}, dict(spec, actual=expected), dict(spec, schema="arbitrary"),
                    dict(spec, checks={}), dict(spec, checks={"ignore": "*"}), facts["values"],
                    dict(spec, checks=dict(spec["checks"], database=1)),
                    dict(spec, checks=dict(spec["checks"], database=False)),
                    dict(spec, checks=dict(spec["checks"], location="True")),
                    dict(spec, checks=dict(spec["checks"], **{"entry.before": "exec()"}))):
            with self.assertRaises(Blocked):
                business.expectation(definition=d, predicates=bad)

    def test_pixels_are_evidence_but_visibility_occlusion_and_disabled_matter(self):
        s = Stream(27)
        view = next(e for e in s.rows if e.get("name") == "geometry" and e["event"] == "view")
        def observation(x, *, width=100, disabled=False, visibility="visible", hit=True):
            geom = geometry([ui.TRIGGER, disabled, x, 72, width, 20], probes=None if width else [])
            view["state"]["signals"]["details"] = [[ui.TRIGGER, None, None, None, None, width, width, 20, 20, geom]]
            view["state"].update(boxes=[[ui.TRIGGER, disabled, x, 72, width, 20]],
                                 surfaces=[[ui.TRIGGER, visibility, hit, None]])
            s.reanchor()
            return read(s)
        first, moved = observation(30), observation(32)
        self.assertNotEqual(first["vector"], moved["vector"])
        self.assertNotEqual(first["events"], moved["events"])
        self.assertEqual(first["actual"], moved["actual"])
        for changed in (observation(300), observation(32, width=0, hit=False), observation(32, disabled=True),
                        observation(32, visibility="hidden"), observation(32, hit=False)):
            self.assertNotEqual(first["actual"], changed["actual"])
        view["state"]["surfaces"].clear()
        s.reanchor()
        with self.assertRaises(Blocked):
            read(s)

    def test_axis_containment_can_be_bound_independently_of_a_second_axis(self):
        d = definition(27)
        prefix = "view/1:geometry/"+ui.TRIGGER
        x, y = prefix+".inside-x", prefix+".inside-y"
        spec = retain(synthetic_packet(d), y)
        business.expectation(definition=d, predicates=spec)
        s = Stream(27)
        state = next(row["state"] for row in s.rows if row["event"] == "view" and row["name"] == "geometry")
        box = [ui.TRIGGER, False, 5, 8, 100, 22]
        state.update(boxes=[box], surfaces=[[ui.TRIGGER, "visible", True, None]])
        state["signals"]["details"] = [[ui.TRIGGER, None, None, None, None, 100, 100, 22, 22, geometry(box)]]

        def measure(left, top):
            box[2:4] = [left, top]
            state["signals"]["details"][0][9] = geometry(box)
            s.reanchor()
            return business.recompute(definition=d, record_only=spec["record_only"],
                                      raw=raw(s.rows), key=s.key, result=s.result, site=s.site)

        within = measure(state["width"]-100, state["height"]-22)
        below = measure(5, state["height"]-21)
        left = measure(-1, 8)
        self.assertEqual(within["actual"], below["actual"])
        self.assertNotEqual(within["events"], below["events"])
        self.assertTrue(within["recorded"][y])
        self.assertFalse(below["recorded"][y])
        self.assertTrue(below["checks"][x])
        self.assertFalse(left["checks"][x])
        self.assertNotEqual(within["actual"], left["actual"])

    def test_first_department_border_uses_the_same_frame_and_never_a_later_box(self):
        for n, point in ((27, "geometry"), (211, "tap"), (212, "tap-next"), (215, "key-Enter")):
            with self.subTest(n=n):
                s = Stream(n)
                event = next(e for e in s.rows if e["event"] == "view" and e["name"] == point)
                frame = event["state"]
                prefix = f'view/{event["index"]}:{point}/first-option.'
                names = [ui.PICKER+"all", *(ui.PICKER+"option-"+s.cat.dept(i) for i in (21, 22))]
                frame["boxes"] = [[k, False, 0, 24+16*i, 100, 16] for i, k in enumerate(names)]
                frame["surfaces"] = [[k, "visible", True, None] for k in names]
                frame["signals"]["details"] = [[k, "option", None, None, None, 100, 100, 16, 16,
                                                  geometry(frame["boxes"][i], i)] for i, k in enumerate(names)]
                frame["options"] = [s.cat.path(i) for i in (21, 22)]
                frame["signals"]["options"] = [[k, True, text]
                                                  for k, text in zip(names, ["all", *frame["options"]])]
                s.reanchor()
                normal = read(s)
                for attr in ("inside-x", "inside-y", "visible", "enabled", "hit"):
                    self.assertIs(normal["checks"][prefix+attr], True)
                frame["signals"]["options"].insert(1, [names[1], False, frame["options"][0]])
                for row in frame["signals"]["details"][1:]:
                    row[9][0] += 1
                s.reanchor()
                self.assertFalse(read(s)["checks"][prefix+"visible"])
                del frame["signals"]["options"][1]
                for row in frame["signals"]["details"][1:]:
                    row[9][0] -= 1
                frame["boxes"][1][1:4] = [True, -1, 40]
                frame["signals"]["details"][1][9] = geometry(frame["boxes"][1], 1)
                s.reanchor()
                moved = read(s)
                self.assertIs(moved["checks"][prefix+"inside-x"], False)
                self.assertIs(moved["checks"][prefix+"inside-y"], True)
                self.assertIs(moved["checks"][prefix+"enabled"], False)
                self.assertNotEqual(normal["actual"], moved["actual"])
                for items in (frame["boxes"], frame["surfaces"], frame["signals"]["details"]):
                    del items[1]
                s.reanchor()
                with self.assertRaises(Blocked):
                    read(s)

    def test_listbox_focus_is_distinct_from_list_presence_and_active_option(self):
        d = definition(213)
        key = "view/1:key-Enter.focus"
        spec = synthetic_packet(d)
        spec["checks"][key] = "listbox"
        business.expectation(definition=d, predicates=spec)
        s = Stream(213)
        frame = next(e["state"] for e in s.rows if e["event"] == "view" and e["index"] == 1)
        frame.update(focused=ui.PICKER+"menu", focused_tag="DIV")
        signals = frame["signals"]
        signals.update(list=[0, 0, 320, 320, 100, 160, "listbox"], list_owner=[ui.PICKER+"menu", "DIV"],
                       active=ui.PICKER+"option-"+s.cat.dept(3))
        departments(s, frame, [3])
        s.reanchor()
        self.assertEqual(read(s)["checks"][key], "outside")
        signals["list_focus"] = True
        s.reanchor()
        self.assertEqual(read(s)["checks"][key], "listbox")
        for change in (dict(list=None), dict(list_focus=1), dict(list_owner=[ui.TRIGGER, "BUTTON"])):
            old = dict(signals)
            signals.update(change)
            s.reanchor()
            with self.assertRaises(Blocked):
                read(s)
            signals.update(old)
        frame["focused_next"] = True
        s.reanchor()
        with self.assertRaises(Blocked):
            read(s)
        frame["focused_next"] = False
        del signals["list_focus"]
        s.reanchor()
        with self.assertRaises(Blocked):
            read(s)

    def test_cold_lookup_and_echo_are_product_facts(self):
        class Idle(Stream):
            def exchange(self, path, *args, **kwargs):
                if not path.startswith(a.OPTIONS):
                    return super().exchange(path, *args, **kwargs)

        s = Stream(11)
        idle = Idle(11)
        self.assertEqual(idle.result["vector"]["lookups"], [])
        self.assertNotEqual(read(s)["actual"], read(idle)["actual"])
        point = next(e for e in s.rows if e.get("point") == "cold-resolved")
        point["state"]["label"] = s.cat.path(999)
        s.reanchor()
        first = read(s)
        for label in (s.cat.label(999), s.cat.target, s.cat.path(3), None):
            point["state"]["label"] = label
            s.reanchor()
            self.assertNotEqual(read(s)["actual"], first["actual"])
        point["state"]["label"] = s.cat.path(999)
        option = next(e for e in s.rows if e.get("path") == a.OPTIONS)
        option["query"] = a.lookup(selected=s.cat.dept(101)).split("?")[1]
        s.trace[-1]["query"] = parse_qs(option["query"])
        s.reanchor()
        self.assertNotEqual(read(s)["actual"], first["actual"])
        s.result["vector"]["lookups"][0]["selected_id"] = [s.cat.target]
        s.rows[-1]["result"] = fingerprint(s.result)
        with self.assertRaises(Blocked):
            read(s)

    def test_observed_old_put_data_differs_from_success_and_cannot_replace_other_reads(self):
        s = Stream(210)
        first = read(s)
        rid = s.row("put-response")["request"]
        for event in s.rows:
            if event.get("request") == rid and "body" in event:
                event.update(a.body_fact(a.CONFIGS, canonical(settings(s.data()))))
        s.reanchor()
        self.assertNotEqual(first["actual"], read(s)["actual"])
        s.row("put-response").update(a.body_fact(a.CONFIGS, canonical(settings(s.db))))
        with self.assertRaises(Blocked):
            read(s)

    def test_business_key_is_not_an_unordered_or_partial_count(self):
        for n in (1, 3, 4, 12, 13, 16, 23, 24, 30, 37, 85, 209, 210, *scenarios.AUXILIARY):
            with self.subTest(n=n):
                d, s = definition(n), Stream(n)
                result = read(s)
                self.assertEqual(result["values"].keys(), business.fields_for(definition=d).keys())
                self.assertEqual(result["actual"], read(Stream(n, site="ae-private-another-site"))["actual"])
                if n in scenarios.SERIES:
                    p = d["parameters"]
                    for position, i in enumerate(p["order"]):
                        item = result["values"]["generation/"+str(i+1)]
                        self.assertEqual(item[:2], [position+1, p["variants"][i]])
                    with self.assertRaises(Blocked):
                        business.fields_for(definition=dict(d, stable_id="unrelated"))
                    moved = synthetic_packet(d)
                    moved["checks"]["elsewhere"] = moved["checks"].pop("state/issued.target")
                    with self.assertRaises(Blocked):
                        business.expectation(definition=d, predicates=moved)

    def test_releases_display_only_observed_markers_and_diagnostic_members(self):
        s = Stream(next(n for n in scenarios.SERIES if scenarios.recipe(n, fingerprint("key"))[1]["variants"]
                        == ["ok", "diagnostic", "error"]))
        first = read(s)
        frame = next(r for r in s.rows if r.get("point") == "release-1")["state"]
        frame["diagnostics"] = s.cat.marker(s.n, 2)
        name = "quota-reset-unmatched-representatives"
        frame["boxes"] = [[name, False, 10, 10, 60, 12]]
        frame["surfaces"] = [[name, "visible", True, None]]
        frame["signals"]["details"] = [[name, None, None, None, None, 60, 60, 12, 12, geometry(frame["boxes"][0])]]
        frame["signals"]["diagnostic"] = [name, True, frame["diagnostics"]]
        frame["signals"]["hints"] = [0]
        s.reanchor()
        measured = read(s)
        self.assertNotEqual(first["actual"], measured["actual"])
        self.assertEqual(measured["values"]["state/release-1"]["diagnostic"], ["G2"])
        self.assertEqual(measured["values"]["generation/2"][3][2][0][0], "member:missing")
        self.assertEqual(measured["values"]["generation/3"][3], 503)
        self.assertEqual(measured["values"]["generation/3"][2][0], 200)
        frame["diagnostics"] = frame["signals"]["diagnostic"][2] = s.cat.marker(s.n, 1)
        s.reanchor()
        self.assertNotEqual(measured["actual"], read(s)["actual"])
        s.row("delivery")["failed"] = True
        with self.assertRaises(Blocked):
            read(s)

    def test_same_count_wrong_role_config_and_timing_not_repairable(self):
        for n, kind in ((24, "principal"), (3, "clock"), (12, "source"), (2, "version")):
            s = Stream(n)
            if kind == "principal":
                s.replace("principal", role="admin")
            elif kind == "clock":
                s.replace("action", page_ms=s.tick+1)
            elif kind == "source":
                switched = next(e for e in s.rows if e["event"] == "database-response" and e["operation"] == "switch")
                switched["raw"] = a.encode(dict(decode(switched["raw"].encode()), source=10)).decode()
            else:
                req = next(e for e in s.rows if e.get("path") == a.VERSION)
                s.rows[req["seq"]].update(a.body_fact(a.VERSION, canonical(dict(code=200, data={}))))
            s.reanchor()
            with self.subTest(kind=kind), self.assertRaises(Blocked):
                read(s)

    def test_observable_permission_status_and_page_values_are_not_measurement_errors(self):
        s = Stream(24)
        first = read(s)
        req = next(e for e in s.rows if e.get("path", "").startswith(a.OPTIONS))
        reply, error = s.rows[req["seq"]:req["seq"]+2]
        reply.update(status=401, **a.body_fact(a.OPTIONS, canonical(dict(code=401))))
        error.update(status=401)
        s.reanchor()
        self.assertNotEqual(first["actual"], read(s)["actual"])
        s = Stream(5)
        first = read(s)
        req = next(e for e in s.rows if e.get("path") == a.OPTIONS)
        req["query"] = a.lookup(page=50).split("?")[1]
        s.trace[1]["query"] = parse_qs(req["query"])
        s.reanchor()
        self.assertNotEqual(first["actual"], read(s)["actual"])
        s = Stream(28)
        first = read(s)
        req = next(e for e in s.rows if e.get("path") == a.CANDIDATES)
        req["query"] = a.candidates(10, s.cat.dept(101)).split("?")[1]
        s.trace[-1]["query"] = parse_qs(req["query"])
        s.reanchor()
        self.assertNotEqual(first["actual"], read(s)["actual"])

    def test_matrix_http_failure_is_measured_only_with_its_original_error(self):
        class Failing(Stream):
            def direct(self, path):
                if path != a.lookup(page=6):
                    return super().direct(path)
                rid = self.emit("service", method="GET", channel="api", path=path)
                body = dict(code=503)
                self.emit("response", request=rid, status=503, **a.body_fact(path, a.encode(body)))
                self.emit("error", request=rid, status=503)
                return body

        s = Failing(1)
        s.result["vector"]["direct"][1][1] = 503
        s.rows[-1]["result"] = fingerprint(s.result)
        self.assertEqual(read(s)["values"]["api"][3][2:], [503, 503])
        s.replace("error", status=504)
        with self.assertRaises(Blocked):
            read(s)

    def test_refresh_final_document_read_and_destination_must_agree(self):
        for issue in ("path", "document", "location", "address", "attached", "request", "missing", "duplicate"):
            s = Stream(210)
            refresh = s.row("refresh")
            frame = [r for r in s.rows if r["event"] == "attached"][-1]
            if issue == "path":
                refresh["path"] = "/unrelated"
            elif issue == "document":
                docs = [r for r in s.rows if "document" in r]
                docs[-1]["document"] = "section=other"
            elif issue == "location":
                s.replace("location", path="/admin/users")
            elif issue == "address":
                next(r for r in s.rows if r.get("point") == "after-refresh")["state"]["address"] = "/admin/users"
            elif issue == "attached":
                frame["path"] = "/admin/users"
            elif issue == "request":
                frame["request"] = s.row("attached")["request"]
            else:
                pos = s.rows.index(refresh)
                s.rows[pos:pos+1] = [] if issue == "missing" else [refresh, deepcopy(refresh)]
                for index, event in enumerate(s.rows, 1):
                    event["seq"] = index
                    if event.get("request", 0) > pos:
                        event["request"] += -1 if issue == "missing" else 1
            s.reanchor()
            with self.subTest(issue=issue), self.assertRaises(Blocked):
                read(s)
