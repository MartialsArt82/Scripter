'use strict';

const appearance = (() => {
  const categories = {
    general: { label: 'Allgemein', icon: 'book-open' },
    science: { label: 'Science-Fiction', icon: 'ufo' },
    romance: { label: 'Liebesroman', icon: 'heart' },
    fantasy: { label: 'Fantasy', icon: 'wand-sparkles' },
    crime: { label: 'Krimi / Thriller', icon: 'fingerprint' },
    history: { label: 'Historischer Roman', icon: 'scroll' },
    adventure: { label: 'Abenteuer', icon: 'compass' },
    drama: { label: 'Drama', icon: 'drama' },
    poetry: { label: 'Gedichtsammlung', icon: 'feather' },
    collection: { label: 'Textsammlung', icon: 'archive' },
    other: { label: 'Andere Kategorie', icon: 'sparkles' }
  };
  const colors = {
    forest: { label: 'Waldgrün', light: ['#36583d','#28452e','#e4ecdd','#f1f1e9','#f7f6f1'], dark: ['#a4c4a0','#bdd5b9','#364a37','#1e251f','#242b25'] },
    ocean: { label: 'Ozeanblau', light: ['#244e78','#1b3b5c','#e1edf8','#eaf1f8','#f2f6fa'], dark: ['#a5cef7','#bbdcfc','#304961','#1c2531','#222c3b'] },
    berry: { label: 'Beerenrot', light: ['#822f50','#66203c','#f5e5ec','#f6edf1','#faf4f6'], dark: ['#f5b0cb','#ffd0e1','#573649','#2c2129','#362730'] },
    clay: { label: 'Terrakotta', light: ['#813b24','#662a18','#f6e8df','#f5eee9','#faf5f0'], dark: ['#f3bb9c','#ffd5b8','#573e32','#2b231f','#362b25'] },
    violet: { label: 'Pflaume', light: ['#634078','#4f2e63','#efe7f7','#f1edf6','#f7f4fa'], dark: ['#d6bdf1','#e9d6fa','#4b3f60','#272231','#30293b'] },
    slate: { label: 'Schiefer', light: ['#405568','#304355','#e6edf2','#eef1f4','#f6f7f8'], dark: ['#bccdde','#d0dce9','#3c4a58','#20252b','#282f36'] }
  };
  const bundledFonts = ['Courier Prime', 'Inter', 'Atkinson Hyperlegible Next', 'Lexend', 'Nunito', 'Work Sans'];
  const commentColors = { yellow: 'Gelb', blue: 'Blau', rose: 'Rosé', green: 'Grün', orange: 'Orange', violet: 'Violett' };
  const fonts = {
    Georgia: 'Georgia, Lora, serif',
    Palatino: 'Palatino, "Palatino Linotype", "Book Antiqua", serif',
    'Times New Roman': '"Times New Roman", "Liberation Serif", serif',
    Garamond: 'Garamond, "EB Garamond", serif',
    Arial: 'Arial, "Liberation Sans", sans-serif',
    Verdana: 'Verdana, "DejaVu Sans", sans-serif',
    ...Object.fromEntries(bundledFonts.slice(1).map(name => [name, `"${name}", sans-serif`])),
    'Courier Prime': '"Courier Prime", monospace'
  };
  const zoomLevels = [75,85,95,100,110,125,150,175,200];
  const textSizes = Array.from({ length: 30 }, (_, index) => 7 + index);
  const lineHeights = Array.from({ length: 14 }, (_, index) => (11 + index) / 10);
  const letterSpacings = Array.from({ length: 21 }, (_, index) => (index - 5) / 10);
  const normalizeProjectStyle = input => ({
    category: Object.hasOwn(categories, input?.category) ? input.category : 'general',
    accent: Object.hasOwn(colors, input?.accent) ? input.accent : 'forest'
  });
  const normalizeAccess = input => ({
    zoom: zoomLevels.includes(input?.zoom) ? input.zoom : null,
    textSize: textSizes.includes(input?.textSize) ? input.textSize : 18,
    lineHeight: lineHeights.includes(input?.lineHeight) ? input.lineHeight : 1.8,
    letterSpacing: letterSpacings.includes(input?.letterSpacing) ? input.letterSpacing : 0,
    highContrast: input?.highContrast === true,
    strongFocus: input?.strongFocus === true,
    reduceMotion: input?.reduceMotion === true
  });
  const fontStack = name => Object.hasOwn(fonts, name) ? fonts[name] : fonts.Georgia;
  const normalizeWriting = input => ({
    theme: input?.theme === 'dark' ? 'dark' : 'light',
    font: Object.hasOwn(fonts, input?.font) ? input.font : 'Georgia'
  });
  const normalizeBookLayout = input => {
    const within = (value, min, max, fallback) => typeof value === 'number' && value >= min && value <= max ? value : fallback;
    return {
      trim: ['trade', 'pocket', 'a5', 'a4', 'us'].includes(input?.trim) ? input.trim : 'trade',
      margins: within(input?.margins, 11, 35, 19),
      size: within(input?.size, 8, 20, 11),
      leading: within(input?.leading, 1.1, 2.2, 1.5),
      pageNumbers: input?.pageNumbers !== false
    };
  };
  return { categories, colors, fonts, bundledFonts, commentColors, zoomLevels, textSizes, lineHeights, letterSpacings, normalizeProjectStyle, normalizeAccess, normalizeWriting, normalizeBookLayout, fontStack };
})();
if (typeof module !== 'undefined') module.exports = appearance;
