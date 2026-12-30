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


def test_original_recognition_is_explicit_escaped_bounded_and_local(tmp_path: Path) -> None:
    got = run_page(
        tmp_path,
        MEETING
        + """
const item=meeting(17,{mode:"dictation",text:"Send to team@example.org.",
  raw_text:"<script>alert(1)</script> send to team at example dot org",shown:"v1"});
S.sel=17; S.hist.items=[item]; S.page="history";
openCheck(item);
return {html:checkSheet.innerHTML, sent:H.requests.filter(r=>r.method==="POST"),
  same:recognitionBeforeFormatting({...item,raw_text:item.text}),
  imported:recognitionBeforeFormatting({...item,metadata:{source:"file"}}),
  long:recognitionBeforeFormatting({...item,raw_text:"x".repeat(12001)})};
""",
    )
    assert "<details><summary>Recognition before formatting</summary>" in got["html"]
    assert "This transcript can also contain mistakes" in got["html"]
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in got["html"]
    assert "<script>" not in got["html"]
    assert got["sent"] == [] and got["same"] == got["imported"] == ""
    assert "x" * 12000 in got["long"] and "x" * 12001 not in got["long"]
    assert "First 12,000 characters shown" in got["long"]


def test_untimed_recording_can_be_replayed_and_stops_with_review(tmp_path: Path) -> None:
    got = run_page(
        tmp_path,
        MEETING
        + """
const item=meeting(18,{mode:"dictation",text:"Use --dry-run at 9 30 a.m. Pacific.",
  duration_seconds:12,audio_path:"retained",shown:"v1",metadata:{}});
S.sel=18; S.hist.items=[item]; S.page="history";
openCheck(item);
const html=checkSheet.innerHTML;
const times=checking.times;
const calls=[];
playFrom=async (row,seconds)=>{calls.push([row.id,seconds]);S.playing=row.id;};
nodes.player.pause=()=>{};
const button={};
await hearCheckRecording(button);
const started=button.textContent;
await hearCheckRecording(button);
const stopped=[button.textContent,S.playing];
await hearCheckRecording(button);
closeCheck();
return {html,times,calls,started,stopped,closed:checking===null,playing:S.playing};
""",
    )
    assert 'data-check="recording">Play recording</button>' in got["html"]
    assert got["times"] == [None, None]
    assert "Hear " not in got["html"]
    assert got["calls"] == [[18, 0], [18, 0]]
    assert got["started"] == "Stop recording playback"
    assert got["stopped"] == ["Play recording", None]
    assert got["closed"] and got["playing"] is None


def test_review_rejects_in_place_edits_and_changed_audio(tmp_path: Path) -> None:
    got = run_page(
        tmp_path,
        MEETING
        + """
let item=meeting(19,{mode:"dictation",text:"At 10:00",raw_text:"at ten",
  audio_path:"old",shown:"v1"});
S.sel=19; S.hist.items=[item]; S.page="history";
const calls=[];
playFrom=async (...args)=>{calls.push(args);};
openCheck(item);
item.raw_text="at eleven";
await hearCheckRecording({});
const closedRaw=checking===null;
openCheck(item);
item.audio_path="replacement";
await hearCheckRecording({});
const closedAudio=checking===null;
openCheck(item);
item.text="At 11:00";
await copyChecked(0);
return {closedRaw,closedAudio,closedText:checking===null,calls,
  copies:H.sent("/api/check/copy")};
""",
    )
    assert got == {
        "closedRaw": True,
        "closedAudio": True,
        "closedText": True,
        "calls": [],
        "copies": [],
    }


def test_whole_recording_replay_wins_over_pending_detail_playback(tmp_path: Path) -> None:
    got = run_page(
        tmp_path,
        MEETING
        + """
const item=meeting(20,{text:"At 10:00.",audio_path:"yes",shown:"v1",metadata:{
  segments:[{text:"At 10:00.",start:3,end:5}]}});
S.sel=20; S.hist.items=[item]; S.page="history";
openCheck(item);
nodes.player.readyState=1;
let plays=0;
nodes.player.play=async()=>{plays++;};
nodes.player.pause=()=>{};
let pending=[];
loadPlayer=async()=>new Promise(resolve=>pending.push(resolve));
const first=hearChecked(0,{});
const last=hearCheckRecording({});
for(const resolve of pending.reverse()) resolve();
await Promise.all([first,last]);
const result=[checking.playing,nodes.player.currentTime,sound.until,plays];
closeCheck();
return result;
""",
    )
    assert got == ["recording", 0, None, 1]


def test_text_only_recordings_never_offer_or_play_audio(tmp_path: Path) -> None:
    got = run_page(
        tmp_path,
        MEETING
        + """
const item=meeting(21,{text:"At 10:00",audio_path:"removed",text_only:true});
S.sel=21; S.hist.items=[item]; S.page="history";
const calls=[];
playFrom=async(...args)=>{calls.push(args);};
openCheck(item);
await hearCheckRecording({});
return {html:checkSheet.innerHTML,calls};
""",
    )
    assert 'data-check="recording"' not in got["html"]
    assert got["calls"] == []
