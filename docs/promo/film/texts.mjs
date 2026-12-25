// Every word the film adds to the app's own screens, in both languages side by side.
// `*...*` is set in medium weight. A title has two lines only where the array has two.
export const TEXTS = {
  ko: {
    title: "Argos 소개 영상",
    play: "재생",
    pause: "일시정지",
    restart: "처음부터",
    seek: "재생 위치",
    hint: "소리 없는 영상이에요. 스페이스로 재생·멈춤, ← →로 2초씩 이동",
    note: "답하는 시간은 줄였어요",
    intro: ["내 Mac에서 도는", "*개인용 AI OS*"],
    outro: ["내 하루는", "*내 Mac 안에*"],
    scenes: {
      today: ["하루가 *한 문장*으로 시작돼요", "할 일을 끝내면 문장도 바로 바뀌어요"],
      chat: ["부탁하면 *일정과 할 일*이 돼요", "스페이스마다 대화, 할 일, 일정, 자료를 함께 둬요"],
      browser: ["웹에서 할 일도 *맡겨요*", "예약이나 결제 버튼은 누르기 전에 물어요"],
      files: ["내 파일에서 찾고 *출처*를 보여 줘요", "PDF, 문서, 옵시디언 노트를 이 Mac에서 색인해요"],
      model: ["*35B 모델*도 이 Mac에서", "메모리는 약 8GB만 써요", "Apple Silicon, 메모리 16GB 이상"],
      private: ["비공개는 *클라우드로 보내지 않아요*", "이 Mac이나 내 네트워크의 모델만 답해요"],
      control: ["*지우기 전엔 묻고*, 바꾼 건 되돌려요", "누가 무엇을 바꿨는지 활동 기록에 남아요"],
      quick: ["쓰던 것과 *이어져요*", "앱 안에서는 ⌘K, 다른 앱에서는 ⌘⇧Space"],
      links: [null, "iCloud 캘린더, LMS, GitHub, 옵시디언, MCP"],
    },
  },
  en: {
    title: "Argos intro film",
    play: "Play",
    pause: "Pause",
    restart: "Restart",
    seek: "Position",
    hint: "A silent film. Space plays and pauses, ← → move by 2 seconds",
    note: "Response time shortened",
    intro: ["A *personal AI OS*", "that runs on your Mac"],
    outro: ["Your day stays", "*on your Mac*"],
    scenes: {
      today: ["Your day starts as *one sentence*", "Finish a task and the sentence changes with it"],
      chat: ["*Ask*, and it's on your calendar", "Each space keeps its chat, tasks, events and files"],
      browser: ["*Hand off* the web errands", "It asks before it presses a button that books or pays"],
      files: ["Answers from your files, with *the source*", "PDFs, documents and Obsidian notes, indexed on this Mac"],
      model: ["Even a *35B model*, on this Mac", "It uses about 8 GB of memory", "Apple silicon, 16 GB of memory or more"],
      private: ["Private *stays off the cloud*", "Only models on this Mac or your own network answer"],
      control: ["*It asks before deleting.* You can undo.", "The activity log shows who changed what"],
      quick: ["*Works with* what you use", "⌘K inside the app, ⌘⇧Space from any other"],
      links: [null, "iCloud Calendar, your LMS, GitHub, Obsidian, MCP"],
    },
  },
};

export const ADDRESS = "github.com/sciencemj/argos";
