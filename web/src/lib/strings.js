// Hindi text and advice titles come from the same files the agent uses (never typed here).
import strings from "../../../shared/strings_hi.json";
import library from "../../../agent/paalaguard/data/advice_library.json";

export const hi = (key) => strings[key] ?? null;
export const romanised = (key) => strings._romanised?.[key] ?? null;

export function advice(adviceId) {
  const item = library.find((a) => a.advice_id === adviceId);
  return {
    id: adviceId,
    title: item?.title_en ?? adviceId,
    textHi: item ? hi(item.text_key) : null,
    source: item?.source_url ?? null,
  };
}
