"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";
import { AssistantIcon, MapIcon, SearchIcon } from "@/components/icons";
import { Link, usePathname } from "@/i18n/navigation";

export interface BottomNavProps {
  communeCode?: string | null;
}

export function BottomNav({ communeCode }: BottomNavProps) {
  const t = useTranslations("BottomNav");
  const pathname = usePathname();
  const normalizedPath = pathname.replace(/\/+$/, "") || "/";
  const isHome = normalizedPath === "/";
  const isAssistant = normalizedPath === "/assistant";
  const [homeSection, setHomeSection] = useState<"check" | "map">("check");

  useEffect(() => {
    if (!isHome) return;
    const syncHash = () => {
      setHomeSection(window.location.hash === "#map" ? "map" : "check");
    };
    syncHash();
    window.addEventListener("hashchange", syncHash);
    return () => window.removeEventListener("hashchange", syncHash);
  }, [isHome]);

  const assistantHref = {
    pathname: "/assistant" as const,
    query: communeCode ? { code: communeCode } : undefined,
  };

  return (
    <nav className="bottom-nav" aria-label={t("aria")}>
      {isHome ? (
        <a
          href="#check"
          aria-current={homeSection === "check" ? "page" : undefined}
          onClick={() => setHomeSection("check")}
        >
          <SearchIcon />
          <span className="label-small">{t("check")}</span>
        </a>
      ) : (
        <Link href="/">
          <SearchIcon />
          <span className="label-small">{t("check")}</span>
        </Link>
      )}

      {isHome ? (
        <a
          href="#map"
          aria-current={homeSection === "map" ? "page" : undefined}
          onClick={() => setHomeSection("map")}
        >
          <MapIcon />
          <span className="label-small">{t("map")}</span>
        </a>
      ) : (
        <Link href="/#map">
          <MapIcon />
          <span className="label-small">{t("map")}</span>
        </Link>
      )}

      <Link href={assistantHref} aria-current={isAssistant ? "page" : undefined}>
        <AssistantIcon />
        <span className="label-small">{t("assistant")}</span>
      </Link>
    </nav>
  );
}
