import { useEffect } from "react";
import { useLocation } from "react-router";

// What the browser tab, search engines and screen readers learn about the page shown now.
//   title        the text in the browser tab (and what a screen reader says when the page
//                changes): "About · RoomReset". Without a title it is just "RoomReset".
//   description  the summary under the link in search results; without one, the site's own
//                (the <meta name="description"> in index.html).
//   noindex      a page that must not show up in search results: a scan's page (its id is all it
//                takes to open it, see public/robots.txt), a scanning page, "Page not found".
// The address of an indexed page is its canonical link (without ?… and #…), so every way to
// reach it counts as one page.
const SITE = "RoomReset";
const SITE_DESCRIPTION = document.querySelector('meta[name="description"]')?.content ?? "";

export function usePageTitle(title, { description, noindex = false } = {}) {
  const { pathname } = useLocation();
  useEffect(() => {
    document.title = title ? `${title} · ${SITE}` : SITE;
  }, [title]);

  useEffect(() => {
    setMeta("description", description || SITE_DESCRIPTION);
    setMeta("robots", noindex ? "noindex, nofollow" : null);
    setCanonical(noindex ? null : location.origin + pathname);
    // Leaving the page: back to the site's defaults, so nothing sticks to a page that sets none.
    return () => {
      setMeta("description", SITE_DESCRIPTION);
      setMeta("robots", null);
      setCanonical(null);
    };
  }, [description, noindex, pathname]);
}

// <meta name="…" content="…"> in <head>; null removes it.
function setMeta(name, content) {
  let tag = document.head.querySelector(`meta[name="${name}"]`);
  if (content == null) return tag?.remove();
  if (!tag) {
    tag = document.createElement("meta");
    tag.name = name;
    document.head.append(tag);
  }
  tag.content = content;
}

// <link rel="canonical" href="…"> in <head>; null removes it.
function setCanonical(href) {
  let link = document.head.querySelector('link[rel="canonical"]');
  if (href == null) return link?.remove();
  if (!link) {
    link = document.createElement("link");
    link.rel = "canonical";
    document.head.append(link);
  }
  link.href = href;
}
