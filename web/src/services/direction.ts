const RTL = /[\p{Script=Arabic}\p{Script=Hebrew}\p{Script=Syriac}\p{Script=Thaana}\p{Script=Nko}\p{Script=Adlam}]/u;

/** Count letters, not digits, punctuation, or the contents of links and image paths. */
export function direction(text: string) {
  let balance = 0;
  for (const char of text.replace(/(?:https?:\/\/|MEDIA:)\S+/gi, '')) {
    if (/\p{L}/u.test(char)) balance += RTL.test(char) ? 1 : -1;
  }
  return balance > 0 ? 'rtl' : balance < 0 ? 'ltr' : 'auto';
}
