"""Detail review only operates on text visible to the user and never overwrites it."""

from pathlib import Path

from test_web_app import MEETING, run_page


def test_action_reachable_from_history_meeting_and_palette(tmp_path: Path) -> None:
    got = run_page(
        tmp_path,
        MEETING
        + """
const item = meeting(7, {text:"Check report-11 and port 8080.", shown:"v1"});
S.sel=item.id; S.hist.items=[item]; S.page="history";
const note={...item,mode:"note"};
const actions=itemCommands(note).map(c=>c.action);
const here = COMMANDS.filter(c=>["check-details","save-as-snippet"].includes(c.id))
  .map(c=>[c.id,c.when()]);
return {actions,here,meeting:moreMenu(item),more:moreSheet(note,true),inactive:[
  {...item,status:"failed"}, {...item,status:"cancelled"}, {...item,text:" "},
  {...item,mode:"command"}].map(canCheckDetails)};
""",
    )
    assert {"check-details", "save-as-snippet"} <= set(got["actions"])
    assert dict(got["here"]) == {"check-details": True, "save-as-snippet": False}
    assert 'data-action="check-details"' in got["meeting"]
    assert 'data-action="check-details"' in got["more"]
    assert 'data-action="save-as-snippet"' in got["more"]
    assert got["inactive"] == [False] * 4


def test_open_copy_and_forget_a_detail(tmp_path: Path) -> None:
    got = run_page(
        tmp_path,
        MEETING
        + """
const item = meeting(8, {mode:"dictation",text:"🙂 <b> Send to test@example.com",
  shown:"v1",metadata:{private:true}});
S.sel=item.id; S.hist.items=[item]; S.page="history";
H.routes["/api/check/copy"]=()=>({ok:true});
await click({action:"check-details"});
const html = checkSheet.innerHTML;
await copyChecked(0);
const calls = H.sent("/api/check/copy");
closeCheck();
return {html,calls,open:checkSheet.open,after:checkSheet.innerHTML,cleared:checking===null};
""",
    )
    assert "test@example.com" in got["html"]
    assert "&lt;b&gt;" in got["html"] and "<b> Send" not in got["html"]
    assert "Hear" not in got["html"]
    assert len(got["calls"]) == 1
    assert got["calls"][0]["body"] == {
        "transcript_id": 8,
        "shown": "v1",
        "detail": "test@example.com",
    }
    assert not got["open"] and got["cleared"] and got["after"] == ""


def test_changed_recording_cannot_use_old_preview_or_edit_another_row(tmp_path: Path) -> None:
    got = run_page(
        tmp_path,
        MEETING
        + """
const item = meeting(9,{mode:"note",text:"port eight zero eight zero",shown:"v1"});
S.sel=9; S.hist.items=[item]; S.page="notes";
H.routes["/api/transcripts/9/written"]=()=>({ok:true,text:"DON'T SHOW",shown:"v2"});
openCheck(item);
await previewWritten();
const html=checkSheet.innerHTML;
S.sel=10; S.hist.items=[meeting(10)];
await fixChecked(0);
return {html,editing:S.editing,calls:H.sent("/api/check/copy"),open:checkSheet.open};
""",
    )
    assert "DON'T SHOW" not in got["html"] and "changed" in got["html"]
    assert not got["calls"] and not got["editing"] and not got["open"]


def test_timestamps_require_a_matching_segment_and_retained_audio(tmp_path: Path) -> None:
    got = run_page(
        tmp_path,
        MEETING
        + """
const text = "10:00 on Monday. Again at 10:00 on Tuesday.";
const item=meeting(4, {text, audio_path:"yes",metadata:{segments:[
  {text:"10:00 on Monday.",start:3,end:5}, {text:"Again at 10:00 on Tuesday.",start:8,end:10}
]}});
const spans=checkDetails(text).matches;
return [item, {...item,audio_path:null}, {...item,text_only:true}, {...item,text:"A new 10:00"}]
  .map(row=>detailTimes(row,spans));
""",
    )
    assert got[0] == [[3, 5], [8, 10]]
    assert got[1:] == [[None, None]] * 3


def test_short_context_uses_whole_words_and_separates_sentences(tmp_path: Path) -> None:
    got = run_page(
        tmp_path,
        MEETING
        + """
const text="Keep this private. Email team@example.org before Friday. Do not deploy.";
const item=meeting(4,{text});
const span=checkDetails(text).matches.find(m=>text.slice(m.start,m.end)==="team@example.org");
const row=detailRow({item,times:[null]},span,0);
const long="padding ".repeat(40)+"reach team@example.org before Friday "+"notice ".repeat(40);
const s=long.indexOf("team@example.org");
return {row, cropped:detailRow({item:{...item,text:long},times:[null]},
  {kind:"Email",start:s,end:s+16},0)};
""",
    )
    assert "Email <mark" in got["row"] and "before Friday." in got["row"]
    assert "private." not in got["row"] and "deploy" not in got["row"]
    assert "…padding " in got["cropped"] and " notice…" in got["cropped"]


def test_switching_audio_details_only_plays_the_last_request(tmp_path: Path) -> None:
    got = run_page(
        tmp_path,
        MEETING
        + """
const item=meeting(4, {text:"Email a@example.org. Then b@example.org.",
  audio_path:"yes",metadata:{segments:[
    {text:"Email a@example.org.",start:3,end:5}, {text:"Then b@example.org.",start:8,end:10}
  ]}});
S.sel=4; S.hist.items=[item]; S.page="history";
openCheck(item);
nodes.player.readyState=1;
let plays=0;
nodes.player.play=async()=>{plays++;};
nodes.player.pause=()=>{};
let pending=[];
loadPlayer=async()=>new Promise(resolve=>pending.push(resolve));
const a=hearChecked(0, {});
const b=hearChecked(1, {});
for (const resolve of pending.reverse()) resolve();
await Promise.all([a,b]);
const chosen=[checking.playing,nodes.player.currentTime,sound.until,plays];
closeCheck();
return {chosen,stopped:S.playing===null};
""",
    )
    assert got == {"chosen": [1, 7.5, 10, 1], "stopped": True}
