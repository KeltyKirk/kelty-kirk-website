<?xml version="1.0" encoding="UTF-8"?>
<!-- How sitemap.xml looks when someone opens it in a browser. Search engines
     read the XML itself and ignore this file. -->
<xsl:stylesheet version="1.0"
  xmlns:xsl="http://www.w3.org/1999/XSL/Transform"
  xmlns:s="http://www.sitemaps.org/schemas/sitemap/0.9"
  xmlns:kk="https://keltykirk.org.uk/sitemap">
<xsl:output method="html" encoding="UTF-8" indent="yes" doctype-system="about:legacy-compat"/>
<xsl:template match="/">
<html lang="en-GB">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<meta name="robots" content="noindex"/>
<title>Site map | Kelty Kirk</title>
<link rel="icon" href="favicon.ico"/>
<style>
@font-face { font-family: "Space Grotesk"; font-weight: 300 700; font-display: swap;
  src: url("fonts/space-grotesk-latin.woff2") format("woff2"); }
:root { --ink: #14181C; --muted: #4C5257; --ground: #FBFBF9; --wash: #E7ECF2;
  --accent: #133A5E; --rule: #C9CDD2;
  --font: "Space Grotesk", ui-sans-serif, system-ui, -apple-system, "Segoe UI", Helvetica, Arial, sans-serif; }
* { box-sizing: border-box; }
body { margin: 0; background: var(--ground); color: var(--ink); font-family: var(--font);
  font-size: clamp(1.125rem, 0.35vw + 1.05rem, 1.3125rem); line-height: 1.5; }
header { background: var(--accent); color: #fff; padding: 1.25rem clamp(1.25rem, 5vw, 4.5rem); }
header a { color: #fff; font-weight: 700; text-decoration: none; font-size: 1.15em; }
main { max-width: 46rem; padding: clamp(2rem, 5vw, 4rem) clamp(1.25rem, 5vw, 4.5rem); }
h1 { font-size: clamp(2.1rem, 3vw + 1.3rem, 3.6rem); line-height: 1.05; margin: 0 0 0.5rem; letter-spacing: -0.02em; }
p { color: var(--muted); margin: 0 0 2rem; max-width: 38rem; }
p a { color: var(--accent); }
ol { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--rule); }
li { border-bottom: 1px solid var(--rule); }
li a { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 0.25rem 1rem;
  padding: 0.85rem 0.5rem; color: var(--ink); text-decoration: none; }
li a:hover, li a:focus-visible { background: var(--wash); }
li a:focus-visible { outline: 3px solid var(--accent); outline-offset: -3px; }
.name { font-weight: 600; color: var(--accent); }
.url { color: var(--muted); font-size: 0.8em; overflow-wrap: anywhere; }
</style>
</head>
<body>
<header><a href="./">Kelty Kirk</a></header>
<main>
<h1>Site map</h1>
<p>Every page on the Kelty Kirk website, <xsl:value-of select="count(s:urlset/s:url)"/> in all.
This list is mainly for search engines. To find your way around, start from the
<a href="./">home page</a>.</p>
<ol>
<xsl:for-each select="s:urlset/s:url">
<li><a href="{s:loc}">
<span class="name"><xsl:choose>
<xsl:when test="kk:title"><xsl:value-of select="kk:title"/></xsl:when>
<xsl:otherwise><xsl:value-of select="s:loc"/></xsl:otherwise>
</xsl:choose></span>
<span class="url"><xsl:value-of select="s:loc"/></span>
</a></li>
</xsl:for-each>
</ol>
</main>
</body>
</html>
</xsl:template>
</xsl:stylesheet>
