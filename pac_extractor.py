#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Extracteur universel Spreadtrum / Unisoc .PAC → FDL.

Format binaire documenté par la communauté (pacExtractor public domain,
PacTool, upac). Compatible BP_R1.0.0 / BP_R2.0.1 et variantes à magic
0xFFFAFFFA. Aucun firmware propriétaire n'est embarqué.
"""

from __future__ import annotations

import hashlib
import json
import re
import struct
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Optional

from op_log import OperationLog
from unisoc_profiles import (
    LOADERS_DIR,
    UnisocProfile,
    get_profile,
    list_profiles,
    match_profile_by_model,
)

LogFn = Callable[[str], None]

PAC_MAGIC = 0xFFFAFFFA
PAC_HEADER_SIZE = 2124
FILE_HEADER_SIZE = 2580

# Header 2124 octets (UTF-16LE pour les chaînes)
PAC_HEADER_FMT = "<44sII512s512sIIIIIII200sIII800sIHH"
# Entrée fichier 2580 octets
FILE_HEADER_FMT = "<I512s512s504sIIIIIIII5I996s"

assert struct.calcsize(PAC_HEADER_FMT) == PAC_HEADER_SIZE
assert struct.calcsize(FILE_HEADER_FMT) == FILE_HEADER_SIZE

# Identifiants FDL rencontrés dans les PAC (casse variable)
FDL1_IDS = {"fdl", "fdl1", "fdl_1", "fd1", "preloader", "spl"}
FDL2_IDS = {"fdl2", "fdl_2", "fd2", "lk_fdl2", "lk-fdl2", "uboot_fdl"}

# Adresses FDL1 → famille chipset (connaissance publique spd_dump / XML OEM)
CHIPSET_BY_FDL1_ADDR: dict[int, tuple[str, str]] = {
    0x5000: ("Spreadtrum legacy", "SC6530/SC6531"),
    0x5500: ("Unisoc Tiger T310", "ums312 / T310"),
    0x65000800: ("Unisoc ums9230 family", "T606/T610/T612/T616"),
    0x00005000: ("Spreadtrum SC98xx", "SC9832E/SC9863A area"),
}

# Indices produit → chipset plus précis
PRODUCT_CHIPSET_HINTS: list[tuple[tuple[str, ...], str, str]] = [
    (("RMX3581", "RMX3623", "RE5887", "C30"), "Unisoc Tiger T612", "ums9230 / T612_64"),
    (("RMX3501", "RMX3503", "C31"), "Unisoc Tiger T612", "ums9230 / T612_64"),
    (("RMX3624", "RMX3627", "C33"), "Unisoc Tiger T612", "ums9230 / T612_64"),
    (("T606", "ums9230_6h10"), "Unisoc Tiger T606", "ums9230 / T606_64"),
    (("T610",), "Unisoc Tiger T610", "ums9230 / T610_64"),
    (("T616",), "Unisoc Tiger T616", "ums9230 / T616_64"),
    (("SC9863", "9863"), "Unisoc SC9863A", "SC9863A"),
    (("SC9832", "9832"), "Unisoc SC9832E", "SC9832E"),
]


def _u16(raw: bytes) -> str:
    try:
        return raw.decode("utf-16le", errors="ignore").split("\x00", 1)[0].strip()
    except Exception:  # noqa: BLE001
        return ""


def _u64(hi: int, lo: int) -> int:
    return (int(hi) << 32) | int(lo)


def _sha256(path: Path, limit: int | None = None) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        if limit is None:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        else:
            remaining = limit
            while remaining > 0:
                chunk = f.read(min(1024 * 1024, remaining))
                if not chunk:
                    break
                h.update(chunk)
                remaining -= len(chunk)
    return h.hexdigest()


def _norm_id(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


@dataclass
class PacEntry:
    index: int
    file_id: str
    file_name: str
    size: int
    offset: int
    file_flag: int
    check_flag: int
    can_omit: int
    addr_num: int
    addrs: tuple[int, ...]

    @property
    def has_data(self) -> bool:
        return self.size > 0 and self.offset > 0 and self.file_flag != 0

    @property
    def primary_addr(self) -> int | None:
        if self.addr_num <= 0:
            return None
        if self.addrs and self.addrs[0]:
            return int(self.addrs[0])
        return None


@dataclass
class PacInfo:
    path: Path
    version: str
    product_name: str
    firmware_name: str
    product_alias: str
    file_count: int
    file_table_offset: int
    magic: int
    file_size: int
    entries: list[PacEntry] = field(default_factory=list)
    xml_text: str = ""
    chipset: str = "inconnu"
    platform: str = "inconnu"
    fdl1: Optional[PacEntry] = None
    fdl2: Optional[PacEntry] = None
    matched_profile_id: Optional[str] = None
    warnings: list[str] = field(default_factory=list)

    def summary_dict(self) -> dict:
        d = {
            "path": str(self.path),
            "version": self.version,
            "product_name": self.product_name,
            "firmware_name": self.firmware_name,
            "product_alias": self.product_alias,
            "file_count": self.file_count,
            "file_size": self.file_size,
            "chipset": self.chipset,
            "platform": self.platform,
            "matched_profile_id": self.matched_profile_id,
            "fdl1": None,
            "fdl2": None,
            "warnings": self.warnings,
        }
        if self.fdl1:
            d["fdl1"] = {
                "id": self.fdl1.file_id,
                "name": self.fdl1.file_name,
                "size": self.fdl1.size,
                "addr": self.fdl1.primary_addr,
                "addr_hex": f"0x{self.fdl1.primary_addr:X}" if self.fdl1.primary_addr is not None else None,
            }
        if self.fdl2:
            d["fdl2"] = {
                "id": self.fdl2.file_id,
                "name": self.fdl2.file_name,
                "size": self.fdl2.size,
                "addr": self.fdl2.primary_addr,
                "addr_hex": f"0x{self.fdl2.primary_addr:X}" if self.fdl2.primary_addr is not None else None,
            }
        return d


@dataclass
class FdlExtractResult:
    ok: bool
    info: PacInfo
    out_dir: Path
    fdl1_path: Optional[Path] = None
    fdl2_path: Optional[Path] = None
    fdl1_sha256: str = ""
    fdl2_sha256: str = ""
    compatibility: list[str] = field(default_factory=list)
    profile: Optional[UnisocProfile] = None
    manifest_path: Optional[Path] = None


class PacError(Exception):
    pass


class PacExtractor:
    """Analyse et extraction FDL depuis un firmware .pac."""

    def __init__(self, log: Optional[LogFn] = None, op_log: Optional[OperationLog] = None):
        self.op = op_log
        self.log: LogFn = log or (op_log.as_print() if op_log else print)

    def _msg(self, message: str, **data) -> None:
        if self.op:
            self.op.info(message, **data)
        else:
            self.log(message)

    # ------------------------------------------------------------------ parse
    def analyze(self, pac_path: Path | str) -> PacInfo:
        path = Path(pac_path).expanduser().resolve()
        self._msg(f"Analyse PAC : {path}")
        if not path.is_file():
            raise PacError(f"Fichier introuvable : {path}")
        size = path.stat().st_size
        if size < PAC_HEADER_SIZE:
            raise PacError("Fichier trop petit pour être un PAC.")

        with path.open("rb") as f:
            head = f.read(4)
            if head[:2] == b"PK":
                raise PacError("Ce fichier est une archive ZIP, pas un PAC binaire Spreadtrum.")

            f.seek(0)
            hdr = f.read(PAC_HEADER_SIZE)
            (
                ver_raw,
                hi_size,
                lo_size,
                product_raw,
                fw_raw,
                file_count,
                file_off,
                _mode,
                _flash,
                _nand_s,
                _nv,
                _nand_p,
                alias_raw,
                _oma1,
                _oma2,
                _preload,
                _reserved,
                magic,
                _crc1,
                _crc2,
            ) = struct.unpack(PAC_HEADER_FMT, hdr)

            if magic != PAC_MAGIC:
                raise PacError(f"Magic invalide : 0x{magic:08X} (attendu 0xFFFAFFFA)")

            version = _u16(ver_raw)
            product = _u16(product_raw)
            firmware = _u16(fw_raw)
            alias = _u16(alias_raw)
            declared = _u64(hi_size, lo_size)

            if declared and declared != size:
                # Certains PAC ont une taille déclarée approximative — on avertit
                warn = f"Taille déclarée {declared} ≠ taille fichier {size}"
            else:
                warn = ""

            if file_off < PAC_HEADER_SIZE:
                file_off = PAC_HEADER_SIZE

            entries: list[PacEntry] = []
            f.seek(file_off)
            for i in range(file_count):
                blob = f.read(FILE_HEADER_SIZE)
                if len(blob) < FILE_HEADER_SIZE:
                    raise PacError(f"Table de fichiers tronquée à l'entrée {i}")
                (
                    length,
                    id_raw,
                    name_raw,
                    _sz_name,
                    hi_psz,
                    hi_off,
                    lo_psz,
                    file_flag,
                    check_flag,
                    lo_off,
                    can_omit,
                    addr_num,
                    a0,
                    a1,
                    a2,
                    a3,
                    a4,
                    _res,
                ) = struct.unpack(FILE_HEADER_FMT, blob)
                if length not in (0, FILE_HEADER_SIZE) and length < 100:
                    # certaines variantes mettent une autre taille ; on tolère si magic OK
                    pass
                entry = PacEntry(
                    index=i,
                    file_id=_u16(id_raw),
                    file_name=_u16(name_raw),
                    size=_u64(hi_psz, lo_psz),
                    offset=_u64(hi_off, lo_off),
                    file_flag=file_flag,
                    check_flag=check_flag,
                    can_omit=can_omit,
                    addr_num=addr_num,
                    addrs=(a0, a1, a2, a3, a4),
                )
                entries.append(entry)

            xml_text = self._find_xml(f, file_off, file_count, entries, size)

        info = PacInfo(
            path=path,
            version=version,
            product_name=product,
            firmware_name=firmware,
            product_alias=alias,
            file_count=file_count,
            file_table_offset=file_off,
            magic=magic,
            file_size=size,
            entries=entries,
            xml_text=xml_text,
        )
        if warn:
            info.warnings.append(warn)

        if version and version not in ("BP_R1.0.0", "BP_R2.0.1"):
            info.warnings.append(f"Version PAC non standard : {version!r} (magic OK, on continue)")

        info.fdl1, info.fdl2 = self._pick_fdl(entries, xml_text)
        self._enrich_chipset(info)
        self._match_profile(info)

        self._msg(
            "PAC OK",
            product=product,
            firmware=firmware,
            files=file_count,
            chipset=info.chipset,
            fdl1=info.fdl1.file_name if info.fdl1 else None,
            fdl2=info.fdl2.file_name if info.fdl2 else None,
        )
        if self.op:
            self.op.event("pac_analyzed", info.summary_dict(), message="Analyse PAC terminée")
        return info

    def _find_xml(
        self,
        f,
        file_off: int,
        file_count: int,
        entries: list[PacEntry],
        size: int,
    ) -> str:
        """Cherche un bloc XML embarqué entre la table et les data."""
        table_end = file_off + file_count * FILE_HEADER_SIZE
        data_starts = sorted(e.offset for e in entries if e.offset > table_end)
        end = data_starts[0] if data_starts else min(size, table_end + 2_000_000)
        span = max(0, end - table_end)
        if span < 16:
            return ""
        # Limiter la lecture XML (souvent < 512 Ko)
        read_len = min(span, 2_000_000)
        f.seek(table_end)
        blob = f.read(read_len)
        # XML peut être UTF-16LE ou UTF-8
        for enc in ("utf-16le", "utf-8", "utf-16"):
            try:
                text = blob.decode(enc, errors="ignore")
            except Exception:  # noqa: BLE001
                continue
            if "<" in text and ("BMAConfig" in text or "Product" in text or "FDL" in text):
                # tronquer au premier gros bloc XML
                start = text.find("<")
                return text[start:start + 500_000]
        # Heuristique : chercher "<?xml" en UTF-16LE
        marker = "<?xml".encode("utf-16le")
        idx = blob.find(marker)
        if idx >= 0:
            return blob[idx:].decode("utf-16le", errors="ignore")[:500_000]
        marker8 = b"<?xml"
        idx = blob.find(marker8)
        if idx >= 0:
            return blob[idx:].decode("utf-8", errors="ignore")[:500_000]
        return ""

    def _pick_fdl(
        self, entries: list[PacEntry], xml_text: str
    ) -> tuple[Optional[PacEntry], Optional[PacEntry]]:
        fdl1 = fdl2 = None
        for e in entries:
            nid = _norm_id(e.file_id)
            nname = _norm_id(e.file_name)
            if not e.has_data and e.size == 0:
                continue
            if nid in FDL1_IDS or nname.startswith("fdl1") or (nid == "fdl" and fdl1 is None):
                if nid in FDL2_IDS or "fdl2" in nname:
                    pass
                elif fdl1 is None:
                    fdl1 = e
            if nid in FDL2_IDS or "fdl2" in nname or nname.startswith("lkfdl2"):
                if fdl2 is None:
                    fdl2 = e

        # Repli : IDs exacts courants
        if fdl1 is None:
            for e in entries:
                if e.file_id.upper() in ("FDL", "FDL1") and e.size > 0:
                    fdl1 = e
                    break
        if fdl2 is None:
            for e in entries:
                if e.file_id.upper() in ("FDL2",) and e.size > 0:
                    fdl2 = e
                    break

        # Adresses depuis XML si absentes
        if xml_text:
            xml_addrs = self._xml_fdl_addrs(xml_text)
            if fdl1 and not fdl1.primary_addr and "fdl1" in xml_addrs:
                fdl1 = replace(fdl1, addrs=(xml_addrs["fdl1"], 0, 0, 0, 0), addr_num=1)
            if fdl2 and not fdl2.primary_addr and "fdl2" in xml_addrs:
                fdl2 = replace(fdl2, addrs=(xml_addrs["fdl2"], 0, 0, 0, 0), addr_num=1)

        return fdl1, fdl2

    def _xml_fdl_addrs(self, xml_text: str) -> dict[str, int]:
        out: dict[str, int] = {}
        try:
            # Nettoyer caractères nuls éventuels
            cleaned = xml_text.replace("\x00", "")
            # Parfois plusieurs racines — prendre le premier gros élément
            start = cleaned.find("<")
            if start < 0:
                return out
            root = ET.fromstring(cleaned[start:])
        except ET.ParseError:
            # fallback regex
            for m in re.finditer(
                r'id\s*=\s*"(FDL2?)"[^>]*>.*?base\s*=\s*"(0x[0-9A-Fa-f]+)"',
                xml_text,
                flags=re.I | re.S,
            ):
                key = "fdl1" if m.group(1).upper() == "FDL" else "fdl2"
                if m.group(1).upper() == "FDL2":
                    key = "fdl2"
                out[key] = int(m.group(2), 16)
            return out

        def walk(node: ET.Element):
            tag = node.tag.split("}")[-1] if "}" in node.tag else node.tag
            attrs = {k.lower(): v for k, v in node.attrib.items()}
            if tag.lower() == "file" or "id" in attrs:
                fid = _norm_id(attrs.get("id", attrs.get("id_name", "")))
                base = None
                for child in node:
                    ctag = child.tag.split("}")[-1] if "}" in child.tag else child.tag
                    cat = {k.lower(): v for k, v in child.attrib.items()}
                    if ctag.lower() in ("block", "blocks") and "base" in cat:
                        try:
                            base = int(cat["base"], 0)
                        except ValueError:
                            pass
                if base is not None:
                    if fid in FDL1_IDS or fid == "fdl":
                        out.setdefault("fdl1", base)
                    if fid in FDL2_IDS:
                        out.setdefault("fdl2", base)
            for child in node:
                walk(child)

        walk(root)
        return out

    def _enrich_chipset(self, info: PacInfo) -> None:
        blob = " ".join(
            [
                info.product_name,
                info.firmware_name,
                info.product_alias,
                info.version,
                info.xml_text[:8000],
            ]
        )
        upper = blob.upper()

        for keys, chip, plat in PRODUCT_CHIPSET_HINTS:
            if any(k.upper() in upper for k in keys):
                info.chipset, info.platform = chip, plat
                break

        addr = info.fdl1.primary_addr if info.fdl1 else None
        if addr is not None and addr in CHIPSET_BY_FDL1_ADDR:
            family, plat = CHIPSET_BY_FDL1_ADDR[addr]
            if info.chipset == "inconnu":
                info.chipset = family
            if info.platform == "inconnu":
                info.platform = plat
            elif "ums9230" in plat and "ums9230" not in info.platform:
                info.platform = f"{info.platform} ({plat})"

        if info.chipset == "inconnu" and addr:
            info.chipset = f"Unisoc (FDL1@0x{addr:X})"
            info.platform = f"addr_fdl1=0x{addr:X}"

    def _match_profile(self, info: PacInfo) -> None:
        text = f"{info.product_name} {info.firmware_name} {info.product_alias}"
        p = match_profile_by_model(text)
        if p:
            info.matched_profile_id = p.id
            return
        # match par adresse FDL1
        addr = info.fdl1.primary_addr if info.fdl1 else None
        if addr is not None:
            for cand in list_profiles():
                if cand.fdl1_addr == addr:
                    info.matched_profile_id = cand.id
                    info.warnings.append(
                        f"Profil {cand.id} associé via adresse FDL1 (vérifiez le modèle)."
                    )
                    return

    # ------------------------------------------------------------------ extract
    def extract_fdl(
        self,
        pac_path: Path | str,
        out_dir: Path | str | None = None,
        profile_id: str | None = None,
    ) -> FdlExtractResult:
        info = self.analyze(pac_path)
        if not info.fdl1 or not info.fdl2:
            missing = []
            if not info.fdl1:
                missing.append("FDL1")
            if not info.fdl2:
                missing.append("FDL2")
            raise PacError(
                f"Entrées {', '.join(missing)} introuvables dans le PAC. "
                f"IDs vus : {', '.join(e.file_id or e.file_name for e in info.entries[:20])}"
            )

        # Dossier de sortie
        pid = profile_id or info.matched_profile_id
        if out_dir is None:
            if pid:
                dest = LOADERS_DIR / pid
            else:
                slug = self._slug(info.product_name or info.path.stem)
                dest = LOADERS_DIR / f"from_pac_{slug}"
        else:
            dest = Path(out_dir)
        dest.mkdir(parents=True, exist_ok=True)

        self._msg(f"Extraction FDL → {dest}")
        fdl1_out = dest / "fdl1-sign.bin"
        fdl2_out = dest / "fdl2-sign.bin"

        with info.path.open("rb") as f:
            self._copy_range(f, info.fdl1.offset, info.fdl1.size, fdl1_out)
            self._copy_range(f, info.fdl2.offset, info.fdl2.size, fdl2_out)

        # Conserver aussi les noms d'origine
        if info.fdl1.file_name:
            alt1 = dest / Path(info.fdl1.file_name).name
            if alt1.resolve() != fdl1_out.resolve():
                alt1.write_bytes(fdl1_out.read_bytes())
        if info.fdl2.file_name:
            alt2 = dest / Path(info.fdl2.file_name).name
            if alt2.resolve() != fdl2_out.resolve():
                alt2.write_bytes(fdl2_out.read_bytes())

        if info.xml_text:
            (dest / "pac_config.xml").write_text(info.xml_text[:2_000_000], encoding="utf-8", errors="replace")

        sha1 = _sha256(fdl1_out)
        sha2 = _sha256(fdl2_out)
        compat = self.verify_compatibility(info, fdl1_out, fdl2_out)

        profile = self._ensure_profile(info, pid)
        manifest = {
            "source_pac": str(info.path),
            "product_name": info.product_name,
            "firmware_name": info.firmware_name,
            "chipset": info.chipset,
            "platform": info.platform,
            "profile_id": profile.id if profile else pid,
            "fdl1": {
                "path": fdl1_out.name,
                "source_id": info.fdl1.file_id,
                "source_name": info.fdl1.file_name,
                "addr": info.fdl1.primary_addr,
                "size": info.fdl1.size,
                "sha256": sha1,
            },
            "fdl2": {
                "path": fdl2_out.name,
                "source_id": info.fdl2.file_id,
                "source_name": info.fdl2.file_name,
                "addr": info.fdl2.primary_addr,
                "size": info.fdl2.size,
                "sha256": sha2,
            },
            "compatibility": compat,
            "warnings": info.warnings,
        }
        manifest_path = dest / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")

        result = FdlExtractResult(
            ok=not any(c.startswith("❌") for c in compat),
            info=info,
            out_dir=dest,
            fdl1_path=fdl1_out,
            fdl2_path=fdl2_out,
            fdl1_sha256=sha1,
            fdl2_sha256=sha2,
            compatibility=compat,
            profile=profile,
            manifest_path=manifest_path,
        )

        for line in compat:
            self._msg(line)
        self._msg(
            "Extraction terminée",
            out=str(dest),
            fdl1=fdl1_out.name,
            fdl2=fdl2_out.name,
            ok=result.ok,
        )
        if self.op:
            self.op.event(
                "pac_extract_done",
                {
                    "out_dir": str(dest),
                    "ok": result.ok,
                    "fdl1_sha256": sha1,
                    "fdl2_sha256": sha2,
                    "compatibility": compat,
                },
                message="Extraction FDL terminée",
            )
        return result

    def _copy_range(self, f, offset: int, size: int, dest: Path) -> None:
        if offset <= 0 or size <= 0:
            raise PacError(f"Offset/taille invalides pour {dest.name}")
        f.seek(offset)
        remaining = size
        with dest.open("wb") as out:
            while remaining > 0:
                chunk = f.read(min(1024 * 1024, remaining))
                if not chunk:
                    raise PacError(f"EOF prématuré en lisant {dest.name}")
                out.write(chunk)
                remaining -= len(chunk)
        self._msg(f"  Écrit {dest.name} ({size} octets)")

    def verify_compatibility(
        self, info: PacInfo, fdl1: Path, fdl2: Path
    ) -> list[str]:
        """Vérifie taille, adresses, cohérence profil / chipset."""
        lines: list[str] = []
        s1, s2 = fdl1.stat().st_size, fdl2.stat().st_size
        if s1 < 1024:
            lines.append(f"❌ FDL1 trop petit ({s1} o) — extraction corrompue ?")
        elif s1 > 8 * 1024 * 1024:
            lines.append(f"⚠ FDL1 très grand ({s1} o) — vérifiez l'ID d'entrée")
        else:
            lines.append(f"✅ FDL1 taille OK ({s1} o)")

        if s2 < 1024:
            lines.append(f"❌ FDL2 trop petit ({s2} o) — extraction corrompue ?")
        elif s2 > 32 * 1024 * 1024:
            lines.append(f"⚠ FDL2 très grand ({s2} o)")
        else:
            lines.append(f"✅ FDL2 taille OK ({s2} o)")

        a1 = info.fdl1.primary_addr if info.fdl1 else None
        a2 = info.fdl2.primary_addr if info.fdl2 else None
        if a1:
            lines.append(f"✅ Adresse FDL1 : 0x{a1:X}")
            if a1 in CHIPSET_BY_FDL1_ADDR:
                fam, plat = CHIPSET_BY_FDL1_ADDR[a1]
                lines.append(f"✅ Famille probable : {fam} ({plat})")
        else:
            lines.append("⚠ Adresse FDL1 absente du PAC — renseigner manuellement si besoin")

        if a2:
            lines.append(f"✅ Adresse FDL2 : 0x{a2:X}")
        else:
            lines.append("⚠ Adresse FDL2 absente")

        if info.matched_profile_id:
            prof = get_profile(info.matched_profile_id)
            if prof and a1 and prof.fdl1_addr != a1:
                lines.append(
                    f"⚠ Profil {prof.id} attend FDL1@0x{prof.fdl1_addr:X} "
                    f"mais PAC indique 0x{a1:X}"
                )
            elif prof and a1 and prof.fdl1_addr == a1:
                lines.append(f"✅ Adresse FDL1 compatible profil {prof.id}")
            if prof and a2 and prof.fdl2_addr != a2:
                lines.append(
                    f"⚠ Profil {prof.id} attend FDL2@0x{prof.fdl2_addr:X} "
                    f"mais PAC indique 0x{a2:X}"
                )
            elif prof and a2 and prof.fdl2_addr == a2:
                lines.append(f"✅ Adresse FDL2 compatible profil {prof.id}")

        # Magic ARM / ELF heuristique légère
        raw1 = fdl1.read_bytes()[:4]
        if raw1 in (b"\x7fELF", b"\x00\x00\x00\x00"):
            lines.append("⚠ FDL1 ressemble à ELF/vide — parfois normal si encapsulé")
        lines.append(f"Chipset détecté : {info.chipset} / {info.platform}")
        return lines

    def _ensure_profile(self, info: PacInfo, profile_id: str | None) -> Optional[UnisocProfile]:
        from unisoc_profiles import PROFILES  # mutable registry

        if profile_id and profile_id in PROFILES:
            return PROFILES[profile_id]

        a1 = (info.fdl1.primary_addr if info.fdl1 else None) or 0x65000800
        a2 = (info.fdl2.primary_addr if info.fdl2 else None) or 0x9EFFFE00
        slug = profile_id or f"from_pac_{self._slug(info.product_name or info.path.stem)}"
        if slug in PROFILES:
            return PROFILES[slug]

        brand = "unisoc"
        model = info.product_name or info.path.stem
        low = model.lower()
        if "realme" in low or low.startswith("rmx"):
            brand = "realme"
        elif "tecno" in low:
            brand = "tecno"
        elif "infinix" in low:
            brand = "infinix"

        codes = tuple(
            x
            for x in {
                info.product_name,
                info.product_alias,
                info.path.stem,
            }
            if x
        )
        prof = UnisocProfile(
            id=slug,
            brand=brand,
            model=model[:48],
            codenames=codes[:6] or (slug,),
            chipset=info.chipset,
            platform=info.platform,
            fdl1_addr=int(a1),
            fdl2_addr=int(a2),
            notes=f"Profil généré depuis {info.path.name} ({info.firmware_name})",
        )
        PROFILES[slug] = prof
        self._msg(f"Profil dynamique enregistré : {slug}")
        return prof

    @staticmethod
    def _slug(text: str) -> str:
        s = re.sub(r"[^a-zA-Z0-9]+", "_", text.strip()).strip("_").lower()
        return (s or "unknown")[:40]

    def list_entries(self, pac_path: Path | str) -> PacInfo:
        info = self.analyze(pac_path)
        self._msg(f"{'ID':16} {'NOM':28} {'TAILLE':>12} {'OFFSET':>12} {'ADDR':>12}")
        for e in info.entries:
            addr = f"0x{e.primary_addr:X}" if e.primary_addr else "-"
            self._msg(
                f"{e.file_id[:16]:16} {e.file_name[:28]:28} {e.size:12} {e.offset:12} {addr:>12}"
            )
        return info

    # ------------------------------------------------------- images & plan
    # Fichiers non-flashables (métadonnées PAC) à exclure du plan.
    _PLAN_SKIP_IDS = {"fdl1", "fdl2", "fdl3", "fdl4", "bct", "bt_config"}
    # Le plan firmware ne cible jamais les partitions de verrouillage antivol,
    # indépendamment de SECURITY_PARTITIONS (zone de test erase_frp).
    _PLAN_LOCK_PARTITIONS = {
        "frp", "frp_partition", "persistent", "persist", "proinfo", "misc",
    }

    def extract_images(
        self, pac_path: Path | str, out_dir: Path | str | None = None
    ) -> tuple[PacInfo, Path, list[dict]]:
        """
        Extrait TOUTES les images de données du PAC (firmware complet)
        et retourne (info, dossier, liste [{partition, file, size, sha256}]).
        """
        info = self.analyze(pac_path)
        dest = Path(out_dir) if out_dir else info.path.parent / (info.path.stem + "_images")
        images_dir = dest / "images"
        images_dir.mkdir(parents=True, exist_ok=True)

        items: list[dict] = []
        with info.path.open("rb") as f:
            for e in info.entries:
                if not e.has_data or e.size > 4 * 1024 * 1024 * 1024:
                    continue
                fid = (e.file_id or "").lower()
                name = Path(e.file_name or f"entry_{e.index}.bin").name
                out = images_dir / name
                try:
                    self._copy_range(f, e.offset, e.size, out)
                except PacError as ex:
                    info.warnings.append(f"Entrée {fid or name} ignorée : {ex}")
                    continue
                items.append(
                    {
                        "entry_index": e.index,
                        "file_id": e.file_id,
                        "partition": fid or self._slug(name),
                        "file": str(out),
                        "size": e.size,
                        "sha256": _sha256(out),
                    }
                )
        return info, dest, items

    def build_flash_plan(self, pac_path: Path | str, out_dir: Path | str | None = None) -> dict:
        """
        Produit un plan de flash (flash_plan.json) pour `unisoc flash`.
        Écarte FDL/métadonnées et partitions crypto/TEE.
        Les images frp/persist restent dans le plan (effacement FRP via erase_frp).
        """
        from unisoc_backend import SECURITY_PARTITIONS

        info, dest, items = self.extract_images(pac_path, out_dir)
        plan: list[dict] = []
        excluded: list[str] = []
        for it in items:
            part = it["partition"]
            if part in self._PLAN_SKIP_IDS or part.startswith("fdl"):
                excluded.append(f"{part} (loader/métadonnée)")
                continue
            if part in SECURITY_PARTITIONS:
                excluded.append(f"{part} (partition crypto/TEE)")
                continue
            if part in self._PLAN_LOCK_PARTITIONS:
                excluded.append(f"{part} (verrouillage antivol — hors plan firmware)")
                continue
            plan.append({"partition": part, "file": it["file"], "size": it["size"]})

        payload = {
            "source_pac": str(info.path),
            "product_name": info.product_name,
            "firmware_name": info.firmware_name,
            "chipset": info.chipset,
            "platform": info.platform,
            "profile_id": info.matched_profile_id,
            "note": (
                "Vérifier les noms de partitions contre la ptable de l'appareil "
                "(--cli unisoc backup <profil> ptable ptable.bin) avant tout flash."
            ),
            "excluded": excluded,
            "flash_plan": plan,
        }
        plan_path = dest / "flash_plan.json"
        plan_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        payload["plan_path"] = str(plan_path)
        self._msg(f"Plan de flash : {plan_path} ({len(plan)} partitions, {len(excluded)} exclues)")
        return payload


def run_pac_cli(argv: list[str], log: Optional[LogFn] = None) -> int:
    """
    CLI :
      pac info <file.pac>
      pac list <file.pac>
      pac extract <file.pac> [--out DIR] [--profile ID]
      pac plan <file.pac> [--out DIR]
    """
    op = OperationLog(sink=log or print, session_name="pac")
    ext = PacExtractor(op_log=op)
    if not argv:
        print("Usage : pac info|list|extract|plan <fichier.pac> [--out DIR] [--profile ID]")
        return 1

    cmd = argv[0]
    if cmd not in ("info", "list", "extract", "plan"):
        print(f"Sous-commande inconnue : {cmd}")
        return 1
    if len(argv) < 2:
        print("Indiquez le chemin du .pac")
        return 1

    pac = argv[1]
    out_dir = None
    profile = None
    args = argv[2:]
    i = 0
    while i < len(args):
        if args[i] == "--out" and i + 1 < len(args):
            out_dir = args[i + 1]
            i += 2
        elif args[i] == "--profile" and i + 1 < len(args):
            profile = args[i + 1]
            i += 2
        else:
            i += 1

    try:
        if cmd == "info":
            info = ext.analyze(pac)
            print(json.dumps(info.summary_dict(), indent=2, ensure_ascii=False))
            return 0
        if cmd == "list":
            ext.list_entries(pac)
            return 0
        if cmd == "plan":
            payload = ext.build_flash_plan(pac, out_dir=out_dir)
            print(json.dumps(
                {k: v for k, v in payload.items() if k != "flash_plan"}
                | {"partitions": [p["partition"] for p in payload["flash_plan"]]},
                indent=2, ensure_ascii=False,
            ))
            return 0
        result = ext.extract_fdl(pac, out_dir=out_dir, profile_id=profile)
        print(f"Manifest : {result.manifest_path}")
        return 0 if result.ok else 2
    except PacError as e:
        op.error(str(e))
        return 1
    except Exception as e:  # noqa: BLE001
        op.error(f"Erreur inattendue : {e}")
        return 1
