(() => {
  const dataUrl = new URL("search-data.json", document.currentScript.src);
  let dataPromise;

  function load() {
    if (!dataPromise) {
      dataPromise = fetch(dataUrl).then((r) => {
        if (!r.ok) throw new Error(`Data request failed: ${r.status}`);
        return r.json();
      }).catch((error) => {
        dataPromise = null;
        throw error;
      });
    }
    return dataPromise;
  }

  const fold = (s) => s.toLowerCase()
    .replace(/þ/g, "th").replace(/æ/g, "ae").replace(/ð/g, "d")
    .normalize("NFD").replace(/\p{M}/gu, "");

  const words = (s) => s.split(/\s+/u).filter(Boolean);
  const stem = (s) => s.length >= 6 ? s.slice(0, Math.max(4, s.length - 2)) : s;
  const digits = (s) => s.replace(/\./g, "");
  const numeric = (s) => /^\d+$/.test(digits(s));

  function match(term, text) {
    const parts = words(text.replace(/[,;]/g, " "));
    if (parts.includes(term)) return 4;
    if (parts.some((w) => w.startsWith(term))) return 3;
    return text.includes(term) ? 2 : 0;
  }

  function score(terms, title, keywords, notes, code, query) {
    if (numeric(query)) {
      return digits(code).startsWith(digits(query)) ? 100 - code.length : 0;
    }

    let total = 0;

    for (const term of terms) {
      const short = stem(term);
      const best = Math.max(
        match(term, title) * 4, match(short, title) * 3.4,
        match(term, keywords) * 3, match(short, keywords) * 2,
        match(term, notes), match(short, notes) / 2,
      );

      if (!best) return 0;

      const bonus = Math.min(
        words(keywords).filter((w) => w.startsWith(short)).length,
        6,
      ) * 0.25;

      total += best + bonus;
    }

    return total;
  }

  function explain(terms, title, phraseLists) {
    const out = [];

    for (const term of terms) {
      const short = stem(term);
      if (match(short, title)) continue;

      for (const phrases of phraseLists) {
        const found = phrases
          .filter((p) => match(short, p[1]))
          .sort((a, b) =>
            match(term, b[1]) - match(term, a[1])
            || a[0].length - b[0].length
          );

        if (found.length) {
          const [text, , lang] = found[0];

          if (!out.some((p) => p.text === text && p.lang === lang)) {
            out.push({ text, lang });
          }
          break;
        }
      }
    }

    return out.slice(0, 2);
  }

  window.ISAT_STATIC = {
    async search(query, limit = 20) {
      query = query.trim();
      if (!query) return { query, total: 0, results: [] };

      const data = await load();
      const terms = words(fold(query));
      const hits = [];

      for (const [result, title, keywords, notes, code, phrases] of data.index) {
        const value = score(terms, title, keywords, notes, code, query);

        if (value) {
          hits.push({ value, code, result, title, phrases });
        }
      }

      hits.sort((a, b) =>
        b.value - a.value
        || (a.code < b.code ? -1 : a.code > b.code ? 1 : 0)
      );

      return {
        query,
        total: hits.length,
        results: hits.slice(0, limit).map((h) => ({
          ...h.result,
          matched: numeric(query) ? [] : explain(terms, h.title, h.phrases),
        })),
      };
    },

    async detail(code) {
      const data = await load();

      if (!data.details[code]) {
        throw new Error(`Unknown code: ${code}`);
      }

      return data.details[code];
    },
  };
})();