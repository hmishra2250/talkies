"""User-selected links, private items and asynchronous changes to Home."""

from pathlib import Path

from test_web_app import run_page
from test_web_home import USED

PINS = (
    USED
    + """
const source = said(10, 'Review <launch> & "dates"');
const pin = { id: source.id, created_at: source.created_at, label: source.text, mode: source.mode };
recall.pins = [pin];
H.routes["/api/home/pins"] = () => ({ok: true, pins: recall.pins});
H.routes["/api/home/pin"] = ({body}) => {
  recall.pins = body.pinned ? [pin] : [];
  return {ok: true, pins: recall.pins};
};
H.routes["/api/transcripts/10"] = () => ({ok: true, item: source});
await open();
"""
)


def test_unpin_removes_only_the_link_and_escapes_the_preview(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PINS
        + """
const shelf = part("home-pins");
const button = pinButton(source);
await press("pin-remove", {id: "10"});
return {shelf,button,after:part("home-pins"),updated:pinButton(source),
  writes:H.requests.filter(r => r.method !== "GET" && r.path !== "/api/setup")
      .map(r=>[r.path,r.body])};
""",
    )
    assert "&lt;launch&gt; &amp; &quot;dates&quot;" in result["shelf"]
    assert "<launch>" not in result["shelf"]
    assert 'aria-pressed="true"' in result["button"]
    assert 'aria-pressed="false"' in result["updated"]
    assert not result["after"]
    assert result["writes"] == [["/api/home/pin", {"id": 10, "pinned": False}]]


def test_limit_initial_home_height_and_keep_access_to_all_pins(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PINS
        + """
recall.pins = Array.from({length:8}, (_,i) => ({...pin,id:i+1,label:'Saved '+i}));
await loadRecall(); updateHome();
const first = part("home-pins");
await press("pin-expand");
const expanded = part("home-pins");
await press("pin-expand");
return [first,expanded,part("home-pins")];
""",
    )
    assert result[0].count('data-action="pin-open"') == 4 and "Show all 8" in result[0]
    assert result[1].count('data-action="pin-open"') == 8 and "Show fewer" in result[1]
    assert result[0] == result[2]


def test_eligibility_matches_storage_and_private_dictations_have_no_number_key(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        PINS
        + """
const excluded = [{private:true},{guard:{kind:'review'}},
   {transform:{guard:'check',fallback:'original'}}].map((metadata,id)=>({...source,id:id+1,metadata}));
dictated = [...excluded, {...source, status:'cancelled'}, {...source,status:'failed'}];
await loadRecent(); updateHome();
return {allowed:dictated.map(canPin), buttons:dictated.map(pinButton), recent:part("home-recent"),
   copied:key("1"), held:canPin({...source,metadata:{shadow:{guard:"audit"}}})};
""",
    )
    assert not any(result["allowed"]) and not any(result["buttons"])
    assert result["held"] and not result["copied"] and "launch" not in result["recent"]


def test_home_read_begun_before_unpin_or_redaction_never_restores_a_preview(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PINS
        + """
let release;
H.routes["/api/home"] = () => new Promise(done => {release=done});
const pending = loadRecall();
await setPin(10,false);
release({...recall,pins:[pin]}); await pending;
const unpinned = homePins();
H.routes["/api/home/pins"] = () => new Promise(done => {release=done});
const read = loadPins();
savedContentRevision++;
release({ok:true,pins:[pin]}); await read;
return [unpinned,homePins(),S.recall?.pins || []];
""",
    )
    assert result == ["", "", []]


def test_stale_item_identity_cannot_open_an_unrelated_recording(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PINS
        + """
recall.pins = [];
H.routes["/api/transcripts/10"] = () => ({ok:true,item:{...source,created_at:"2030-01-01"}});
await press("pin-open",{id:"10"});
return [S.page,homePins(),nodes.toast.textContent];
""",
    )
    assert result[:2] == ["home", ""] and "no longer available" in result[2]


def test_delayed_pin_write_cannot_put_a_private_item_back(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PINS
        + """
let release;
H.routes["/api/home/pin"] = () => new Promise(done => {release=done});
const pending = setPin(10,true);
replaceItem({...source,metadata:{private:true}});
recall.pins = [];
release({ok:true,pins:[pin]}); await pending;
return [homePins(),part("home-pins"),nodes.toast.textContent];
""",
    )
    assert result[:2] == ["", ""]
    assert "Pinned to Home" not in result[2]


def test_privacy_change_with_failed_refresh_removes_local_previews(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PINS
        + """
S.recent = [source];
S.hist.items = [source];
H.routes["/api/meeting/private"] = () => ({ok:true});
H.routes["/api/transcripts/10"] = () => ({ok:false,error:"Read failed"});
H.routes["/api/home"] = () => ({ok:false,error:"Offline"});
await setPrivate({dataset:{id:"10"}});
return [homePins(),homeSaid().length,canPin(knownItem(10))];
""",
    )
    assert result == ["", 0, False]


def test_pin_copy_is_deliberate_preserves_the_source_and_binds_to_the_preview(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        PINS
        + """
await press("pin-copy",{id:"10"});
return {pin,requests:H.sent("/api/panel/pins/copy").map(r=>r.body),pressed:isPinned(10),
  pasted:H.sent("/api/transcripts/10/paste").length};
""",
    )
    assert result["pressed"] and not result["pasted"]
    assert result["requests"] == [
        {"id": 10, "created_at": result["pin"]["created_at"], "shown": result["pin"]["label"]}
    ]


def test_recent_read_cannot_reverse_a_privacy_change(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PINS
        + """
let release;
H.routes["/api/history"]=()=>new Promise(resolve=>{release=resolve;});
S.recent=[source];
S.hist.items=[source];
const pending=loadRecent();
replaceItem({...source,metadata:{private:true}});
release({ok:true,items:[source]}); await pending;
return [homeSaid(),homePins()];
""",
    )
    assert result == [[], ""]


def test_recovered_prefix_is_labelled_in_history_and_on_the_meeting(tmp_path: Path) -> None:
    from test_web_app import MEETING
    from test_web_meeting import TALK

    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
const item = talk({private:true,history_partial:true});
await open(item);
return {history:detailCard(item),meeting:html("mt-facts"),button:pinButton(item)};
""",
    )
    assert result["button"] == ""
    for where in ("history", "meeting"):
        assert "Only part of this transcript" in result[where]
