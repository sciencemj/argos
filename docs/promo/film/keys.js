// What the field shows after every keystroke. Hangul is written the way the two-set keyboard
// and macOS compose it: a consonant first joins the syllable before it, then leaves with its vowel.
const FIRST = [..."ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"];
const VOWEL = [..."ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ"];
const LAST = ["", ..."ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ"];
const PAIRS = {
  ㅘ: "ㅗㅏ", ㅙ: "ㅗㅐ", ㅚ: "ㅗㅣ", ㅝ: "ㅜㅓ", ㅞ: "ㅜㅔ", ㅟ: "ㅜㅣ", ㅢ: "ㅡㅣ",
  ㄳ: "ㄱㅅ", ㄵ: "ㄴㅈ", ㄶ: "ㄴㅎ", ㄺ: "ㄹㄱ", ㄻ: "ㄹㅁ", ㄼ: "ㄹㅂ", ㄽ: "ㄹㅅ", ㄾ: "ㄹㅌ", ㄿ: "ㄹㅍ", ㅀ: "ㄹㅎ", ㅄ: "ㅂㅅ",
};
const join = (pair) => Object.keys(PAIRS).find((one) => PAIRS[one] === pair);
const syllable = (f, v, l = "") =>
  String.fromCharCode(0xac00 + (FIRST.indexOf(f) * 21 + VOWEL.indexOf(v)) * 28 + LAST.indexOf(l));

export function keystrokes(text) {
  const out = [];
  let done = "";
  let open = null; // the syllable before, as [first, vowel, last]
  for (const char of text) {
    const code = char.charCodeAt(0) - 0xac00;
    if (code < 0 || code > 11171) {
      done += char;
      open = null;
      out.push(done);
      continue;
    }
    const [f, v, l] = [FIRST[Math.floor(code / 588)], VOWEL[Math.floor((code % 588) / 28)], LAST[code % 28]];
    // The first consonant, on the syllable before while that has room for it.
    const last = open && (open[2] ? join(open[2] + f) : f);
    out.push(last && LAST.includes(last) ? done.slice(0, -1) + syllable(open[0], open[1], last) : done + f);
    for (const vowel of PAIRS[v] ? [PAIRS[v][0], v] : [v]) out.push(done + syllable(f, vowel));
    if (l) for (const end of PAIRS[l] ? [PAIRS[l][0], l] : [l]) out.push(done + syllable(f, v, end));
    done += char;
    open = [f, v, l];
  }
  return out;
}
