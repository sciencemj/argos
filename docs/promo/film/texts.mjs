// Every word the film adds to the app's own screens, in both languages side by side.
// `*...*` is set in medium weight, \n is a new line.
const ADDRESS = "github.com/sciencemj/argos";
export const TEXTS = {
  ko: {
    title: "Argos 소개 영상",
    play: "재생",
    pause: "일시정지",
    restart: "처음부터",
    seek: "재생 위치",
    hint: "소리 없는 영상이에요. 스페이스로 재생·멈춤, ← →로 2초씩 이동",
    // The words that stand in the space, by scene: the title, the line under it, the foot.
    boards: {
      intro: ["내 Mac에서 도는\n*개인용 AI OS*", "일정, 할 일, 자료, AI 대화를 앱 하나에서"],
      today: ["하루가 *한 문장*으로 시작돼요", "할 일을 끝내면 문장도 바로 바뀌어요"],
      chat: ["부탁하면\n*일정과 할 일*이\n돼요", "주제별 스페이스에 대화, 할 일,\n일정, 자료를 함께 둬요"],
      browser: ["웹에서 하는 일도\n*맡겨요*", "예약이나 결제 버튼은\n누르기 전에 물어요"],
      files: ["내 파일에서 찾고\n*출처*를 보여 줘요", "PDF, 문서, 옵시디언 노트를 이 Mac 안에서 읽고 찾아요"],
      model: ["*35B 모델*도\n이 Mac에서", "메모리 약 8GB로 돌아요\nApple Silicon, 메모리 16GB 이상"],
      private: ["비공개 스페이스는\n*클라우드로*\n*보내지 않아요*", "이 Mac이나 내 네트워크에\n있는 모델만 답해요"],
      control: ["*지우기 전엔 묻고*,\n바꾼 건\n되돌릴 수 있어요", "MCP로 연결한 다른 에이전트도\n지우려면 허락을 받아야 해요"],
      undo: [null, "누가 언제 무엇을 바꿨는지 활동 기록에 남아요"],
      quick: ["어디서든 *바로 적어요*", "Argos에서는 ⌘K, 다른 앱에서는 ⌘⇧Space"],
      links: ["쓰던 것과 *이어져요*", "iCloud 캘린더, Canvas LMS, GitHub, 옵시디언, MCP"],
      outro: ["내 하루는\n*내 Mac 안에*", "데이터는 이 Mac에 저장해요.\n클라우드 모델은 연결했을 때만 써요", ADDRESS],
    },
    note: "기다리는 시간은 영상에서 줄였어요",
  },
  en: {
    title: "Argos intro film",
    play: "Play",
    pause: "Pause",
    restart: "Restart",
    seek: "Position",
    hint: "A silent film. Space plays and pauses, ← → skip 2 seconds",
    boards: {
      intro: ["A *personal AI OS*\nthat runs on your Mac", "Calendar, tasks, files and AI chat in one app"],
      today: ["Your day, in *one sentence*", "Finish a task and the sentence changes with it"],
      chat: ["*Ask*, and\nit's on your\ncalendar", "Each space keeps its chat, tasks,\nevents and files"],
      browser: ["*Hand off*\nweb errands", "It asks before it books\nor pays for anything"],
      files: ["Answers from your files,\nwith *the source*", "PDFs, documents and Obsidian notes, searched on this Mac"],
      model: ["Even a\n*35B model*,\non this Mac", "Uses about 8 GB\nApple silicon, 16 GB\nof memory or more"],
      private: ["Private spaces\n*stay off*\n*the cloud*", "Answered only by models on\nthis Mac or your own network"],
      control: ["*It asks before*\n*deleting.* You can\nundo changes.", "Other agents, connected over MCP,\nneed your approval to delete too"],
      undo: [null, "The activity log shows who changed what, and when"],
      quick: ["*Jot it down* from anywhere", "⌘K in Argos, ⌘⇧Space in any other app"],
      links: ["*Works with* what you use", "iCloud Calendar, Canvas, GitHub, Obsidian, MCP"],
      outro: ["Your day stays\n*on your Mac*", "Your data is stored on this Mac.\nCloud models are used only if you connect them", ADDRESS],
    },
    note: "Waiting time cut for this video",
  },
};
