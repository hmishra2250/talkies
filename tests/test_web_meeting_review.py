"""A passage suggestion cannot silently replace saved meeting words."""

from pathlib import Path

from test_web_app import MEETING, run_page

REVIEW = (
    MEETING
    + """
const segments=[{start:1,end:4,text:'Use <alpha>.',voice:'1'},
  {start:5,end:8,text:'Then the release.',voice:'2'}];
const item=meeting(7,{shown:'v1',text:'Use <alpha>. Then the release.',
  audio_path:'meeting.wav',metadata:{segments}});
S.page='meeting'; S.meeting={id:7,item};
const endpoint='/api/transcripts/7/meeting-review';
const options=(index=0)=>({ok:true,shown:'v1',index,review:'snapshot',
  original:segments[index].text,start:segments[index].start,end:segments[index].end,
  models:[{value:'current',label:'Meeting model',available:true},
    {value:'large',label:'Cohere Large',available:false,why:'Install in Settings.'}],
  voices:[{value:'1',label:'Alex'},{value:'2',label:'Sam'}],voice:segments[index].voice});
H.routes[endpoint]=({body})=>body.do==='options'?options(body.index):
  body.do==='suggest'?{ok:true,text:'Use beta.',model:body.model}:
  {ok:true,item:{...item,shown:'v2',text:body.text,undo:'undo-key'}};
"""
)


def test_options_and_suggestion_never_apply_or_mutate_saved_words(tmp_path: Path) -> None:
    got = run_page(
        tmp_path,
        REVIEW
        + """
await click({action:'meeting-review-open',lines:'0,1'});
const opened=meetingReviewSheet.innerHTML;
await suggestPassage();
return {opened,html:meetingReviewSheet.innerHTML,text:item.text,
  requests:H.sent(endpoint).map(r=>r.body),draft:passageReview.text};
""",
    )
    assert 'data-review-field="index"' in got["opened"]
    assert "Use &lt;alpha&gt;." in got["opened"]
    assert "Install in Settings." in got["opened"]
    assert got["draft"] == "Use beta."
    assert got["text"] == "Use <alpha>. Then the release."
    assert [r["do"] for r in got["requests"]] == ["options", "suggest"]
    assert got["requests"][1] == {
        "shown": "v1",
        "index": 0,
        "review": "snapshot",
        "do": "suggest",
        "model": "current",
    }


def test_manual_text_and_speaker_apply_uses_explicit_action_and_undo(tmp_path: Path) -> None:
    got = run_page(
        tmp_path,
        REVIEW
        + """
await openMeetingReview(item,[0]);
passageReview.text='Use gamma.'; passageReview.voice='2';
drawMeetingReview();
const warns=meetingReviewSheet.innerHTML.includes("speaker detection again");
await applyPassageReview();
return {warns,calls:H.sent(endpoint).map(r=>r.body),text:S.meeting.item.text,
  open:meetingReviewSheet.open,undo:TAKEN.done.length};
""",
    )
    assert got["warns"]
    assert [r["do"] for r in got["calls"]] == ["options", "apply"]
    assert got["calls"][1] == {
        "shown": "v1",
        "index": 0,
        "review": "snapshot",
        "do": "apply",
        "text": "Use gamma.",
        "voice": "2",
    }
    assert got["text"] == "Use gamma."
    assert not got["open"]
    assert got["undo"]  # existing correction undo is registered


def test_apply_renders_saved_segment_and_refresh_undo_redo_keep_it_visible(tmp_path: Path) -> None:
    got = run_page(
        tmp_path,
        REVIEW
        + """
const changed={...item,shown:'v2',text:'Use gamma. Then the release.',undo:'undo-key',
  metadata:{segments:[{...segments[0],text:'Use gamma.'},segments[1]]}};
H.routes[endpoint]=({body})=>body.do==='options'?options():{ok:true,item:changed};
let undid=false;
H.routes['/api/undo']=()=>({ok:true,item:(undid=!undid)?{...item,undo:'redo-key'}:changed});
mountMeeting(); updateMeeting();
const before=region('mt-lines').innerHTML;
S.insights.set('cached','old insight');
await openMeetingReview(item,[0]);
passageReview.text='Use gamma.';
await applyPassageReview();
const applied=region('mt-lines').innerHTML;
const undoReady=TAKEN.done.length===1 && !nodes.toast.hidden;
const invalidated=S.insights.size===0;
mountMeeting(); updateMeeting(); // intentionally redraw the whole page from current state
const refreshed=region('mt-lines').innerHTML;
await takeBack('undo');
const undone=region('mt-lines').innerHTML;
await takeBack('redo');
return {before,applied,refreshed,undone,redone:region('mt-lines').innerHTML,
  undoReady,invalidated,open:meetingReviewSheet.open};
""",
    )
    assert "Use &lt;alpha&gt;." in got["before"]
    assert all("Use gamma." in got[phase] for phase in ("applied", "refreshed", "redone"))
    assert "Use &lt;alpha&gt;." in got["undone"]
    assert got["undoReady"] and got["invalidated"] and not got["open"]


def test_no_audio_allows_manual_review_but_redaction_and_drafts_block_it(tmp_path: Path) -> None:
    got = run_page(
        tmp_path,
        REVIEW
        + """
delete item.audio_path;
await openMeetingReview(item,[0]);
const html=meetingReviewSheet.innerHTML;
closeMeetingReview();
const allowed=canReviewPassage(item);
item.metadata.redacted=true; const redacted=canReviewPassage(item);
delete item.metadata.redacted;
S.drafts.set(item.id,{text:'Pending edit'}); const draft=canReviewPassage(item);
return {allowed,redacted,draft,html};
""",
    )
    assert got["allowed"] and not got["redacted"] and not got["draft"]
    assert "Recording not retained" in got["html"]
    assert 'data-review="listen"' not in got["html"]
    assert 'data-review="suggest"' not in got["html"]


def test_changed_segments_or_selected_recording_cannot_be_applied(tmp_path: Path) -> None:
    got = run_page(
        tmp_path,
        REVIEW
        + """
await openMeetingReview(item,[0]);
passageReview.text='Changed';
item.metadata.segments[0].start=2;
await applyPassageReview();
const closedOnTiming=!meetingReviewSheet.open;
await openMeetingReview(item,[0]);
passageReview.text='Changed';
S.meeting.id=8; S.meeting.item=meeting(8);
await applyPassageReview();
return {closedOnTiming,closed:!meetingReviewSheet.open,calls:H.sent(endpoint).map(r=>r.body.do)};
""",
    )
    assert got["closedOnTiming"] and got["closed"]
    assert got["calls"] == ["options", "options"]


def test_closed_dialog_discards_late_suggestion(tmp_path: Path) -> None:
    got = run_page(
        tmp_path,
        REVIEW
        + """
await openMeetingReview(item,[0]);
let release;
H.routes[endpoint]=()=>new Promise(resolve=>{release=resolve;});
const pending=suggestPassage();
await H.settle();
closeMeetingReview();
release({ok:true,text:'Late suggestion',model:'current'});
await pending;
return {open:meetingReviewSheet.open,state:passageReview,html:meetingReviewSheet.innerHTML,
  text:item.text,calls:H.sent(endpoint).map(r=>r.body.do)};
""",
    )
    assert not got["open"] and got["state"] is None and got["html"] == ""
    assert got["text"] == "Use <alpha>. Then the release."
    assert got["calls"] == ["options", "suggest"]


def test_failure_preserves_manual_correction_and_has_retry(tmp_path: Path) -> None:
    got = run_page(
        tmp_path,
        REVIEW
        + """
await openMeetingReview(item,[0]);
passageReview.text='My manual correction';
H.routes[endpoint]=()=>({ok:false,error:'Model busy'});
await suggestPassage();
return {text:passageReview.text,saved:item.text,html:meetingReviewSheet.innerHTML,
  busy:passageReview.busy,calls:H.sent(endpoint).map(r=>r.body.do)};
""",
    )
    assert got["text"] == "My manual correction"
    assert got["saved"] == "Use <alpha>. Then the release."
    assert "Model busy" in got["html"] and 'role="alert"' in got["html"]
    assert not got["busy"]
    assert got["calls"] == ["options", "suggest"]


def test_new_suggestion_preserves_manual_draft_and_identifies_actual_model(tmp_path: Path) -> None:
    got = run_page(
        tmp_path,
        REVIEW
        + """
await openMeetingReview(item,[0]);
passageReview.text='My manual correction';
H.routes[endpoint]=()=>({ok:true,text:'Fresh recognized words.',model:'Parakeet v3',
  notice:'Cohere Large was unavailable. The meeting model was used.'});
await suggestPassage();
return {text:passageReview.text,offered:passageReview.offered,html:meetingReviewSheet.innerHTML};
""",
    )
    assert got["text"] == "My manual correction"
    assert got["offered"] == "Fresh recognized words."
    assert "Replace correction with suggestion" in got["html"]
    assert "Suggestion from Parakeet v3" in got["html"]
    assert "Cohere Large was unavailable" in got["html"]


def test_server_options_must_match_visible_segment_and_disabled_model_cannot_run(
    tmp_path: Path,
) -> None:
    got = run_page(
        tmp_path,
        REVIEW
        + """
H.routes[endpoint]=()=>({...options(),voice:'2'});
await openMeetingReview(item,[0]);
const rejected=passageReview.options===null;
const error=meetingReviewSheet.innerHTML;
closeMeetingReview();
H.routes[endpoint]=()=>({...options(),models:[
  {value:'large',label:'Cohere Large',available:false,why:'No audio.'}]});
await openMeetingReview(item,[0]);
passageReview.model='large';
await suggestPassage();
const nullSafe=canReviewPassage({...item,metadata:{segments:[null,...segments]}});
return {rejected,error,nullSafe,calls:H.sent(endpoint).map(r=>r.body.do)};
""",
    )
    assert got["rejected"] and "meeting changed" in got["error"]
    assert got["nullSafe"]
    assert got["calls"] == ["options", "options"]


def test_a_line_from_the_microphone_offers_the_user_and_sends_the_choice(tmp_path: Path) -> None:
    got = run_page(
        tmp_path,
        REVIEW
        + """
const voices=[{value:'you',label:'You'},{value:'room-1',label:'Asha'}];
segments[0].speaker='you'; segments[0].voice='room-1';
H.routes[endpoint]=({body})=>body.do==='options'?{...options(0),voices}:{ok:true,item:{...item,shown:'v2'}};
await openMeetingReview(item,[0]);
const html=meetingReviewSheet.innerHTML;
passageReview.voice='you';
await applyPassageReview();
const now=S.meeting.item;
delete segments[0].voice;  // theirs now: the service says so, and that is no change meanwhile
H.routes[endpoint]=({body})=>({...options(0),shown:now.shown,voices,voice:'you'});
await openMeetingReview(now,[0]);
return {html,sent:H.sent(endpoint).map(r=>r.body)[1],error:passageReview.error,
  again:meetingReviewSheet.innerHTML};
""",
    )
    assert '<option value="you" >You</option>' in got["html"]
    assert got["sent"]["voice"] == "you"
    assert got["error"] == ""
    assert '<option value="you" selected>You</option>' in got["again"]
    assert "Keep current attribution" not in got["again"]
