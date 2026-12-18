"""Portable Excel snapshots for the desktop app. No installed Office required."""
from xml.sax.saxutils import escape
from zipfile import ZipFile, ZIP_DEFLATED
from density import atomic, PORT

NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml."


def tables(run):
    yield ("Summary", ["Reagent","Volume µL","Method","Complete trials","Mean g/mL","Sample SD g/mL","CV",
                       "Room temperature (°C)","Humidity (% RH)"],
           [[run.name,run.volume,name,*stats,run.temperature_c,run.humidity_rh]
            for name,stats in zip(("Aspirated","Dispensed","Combined"),run.stats())], "twtiddpii")
    yield ("Trials", ["Trial","Before g","After aspiration g","After dispense g",
                      "Aspirated mg","Dispensed mg","Net loss mg","Aspirated g/mL",
                      "Dispensed g/mL","Loss %","Status"], list(run.rows()), "idddmmmddpt")
    yield ("Run", ["Parameter","Value"], [
        ["Reagent",run.name],["Pipette volume (µL)",run.volume],["Started",run.started],
        ["Room temperature (°C)",run.temperature_c],["Humidity (% RH)",run.humidity_rh],
        ["Balance ports",", ".join(dict.fromkeys(e.get("port",PORT) for e in run.events))],
        ["Calculation","Density (g/mL) = change in mass (mg) / entered volume (µL)."],
        ["Aspirated","Mass before aspiration minus mass after aspiration."],
        ["Dispensed","Mass after dispense minus mass after aspiration."],
        ["Combined","Average the two densities per completed trial, then average those trial values."],
        ["Loss %","(Aspirated mass − dispensed mass) / aspirated mass. Negative values indicate mass gain."],
        ["Interpretation","Net loss can include tip retention and evaporation. It does not isolate pipette error."],
        ["Assumption","The actual volume transferred equals the pipette setting in each direction."],
        ["Summary","Completed trials only. Mass gains included. CV = sample SD / mean."]], "ti")
    yield ("Readings", ["Time","Trial","Step","Mass g","Raw reply","Undone at","Port"],
           [[e["time"],e["trial"],e["phase"],e["g"],repr(e["raw"]),e.get("undone"),e.get("port",PORT)]
            for e in run.events], "titdttt")


def styles():
    formats = ('0.00000','0.000','0.000%','0.00000000')
    nums = ''.join(f'<numFmt numFmtId="{164+i}" formatCode="{n}"/>' for i,n in enumerate(formats))
    fills = ''.join(f'<fill><patternFill patternType="solid"><fgColor rgb="FF{c}"/></patternFill></fill>'
                    for c in ("144254","E7F6F4","FFE5BB"))
    xfs = ''.join(f'<xf numFmtId="{n}" fontId="{font}" fillId="{fill}" borderId="0" xfId="0" '
                  'applyNumberFormat="1" applyFont="1" applyFill="1"/>'
                  for n,font,fill in [(0,0,0),(0,1,2),(0,0,4)] +
                  [(n,0,f) for f in (0,3) for n in (0,164,165,166,167)])
    return (f'<styleSheet xmlns="{NS}"><numFmts count="4">{nums}</numFmts>'
            '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
            '<font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font></fonts>'
            '<fills count="5"><fill><patternFill patternType="none"/></fill>'
            f'<fill><patternFill patternType="gray125"/></fill>{fills}</fills>'
            '<borders count="1"><border/></borders><cellStyleXfs count="1"><xf numFmtId="0" '
            'fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            f'<cellXfs count="13">{xfs}</cellXfs><cellStyles count="1">'
            '<cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')


def sheet(name, headers, rows, formats):
    assert len(headers) == len(formats)
    widths = [max(14,len(h)+5) for h in headers]
    for row in rows:
        for j, v in enumerate(row):
            if isinstance(v,str):
                widths[j] = max(widths[j], min(110,len(v)+5))
    cols = ''.join(f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>'
                   for i,w in enumerate(widths,1))
    xml = [f'<worksheet xmlns="{NS}"><sheetViews><sheetView workbookViewId="0">'
           '<pane xSplit="1" ySplit="1" topLeftCell="B2" activePane="bottomRight" state="frozen"/>'
           f'</sheetView></sheetViews><cols>{cols}</cols><sheetData>']
    for i,row in enumerate([headers,*rows],1):
        assert len(row)==len(headers)
        xml.append(f'<row r="{i}" ht="{27 if i==1 else 20}" customHeight="1">')
        for j,v in enumerate(row):
            if v is None:
                continue
            ref = f"{chr(65+j)}{i}"
            kind = formats[j] if isinstance(v,(int,float)) else "t"
            style = 1 if i==1 else 3+5*(i%2)+dict(t=0,i=0,d=1,m=2,p=3,w=4)[kind]
            if v in ("Mass gain","Check masses","Incomplete","Partial"):
                style = 2
            if isinstance(v,str):
                txt=escape(''.join(c for c in v if ord(c)>=32))
                xml.append(f'<c r="{ref}" s="{style}" t="inlineStr"><is><t>{txt}</t></is></c>')
            else:
                xml.append(f'<c r="{ref}" s="{style}"><v>{v}</v></c>')
        xml.append('</row>')
    xml.append('</sheetData>')
    if rows and name!="Run":
        xml.append(f'<autoFilter ref="A1:{chr(64+len(headers))}{len(rows)+1}"/>')
    return ''.join(xml)+'</worksheet>'


def write_report(run, path):
    """Write a values-only snapshot. Session JSON remains the source of truth."""
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as out:
        book = [f'<workbook xmlns="{NS}" xmlns:r="{REL}"><sheets>']
        links = [f'<Relationships xmlns="{PKG}"><Relationship Id="styles" Type="{REL}/styles" Target="styles.xml"/>']
        types = ['<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                 '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                 '<Default Extension="xml" ContentType="application/xml"/>'
                 f'<Override PartName="/xl/workbook.xml" ContentType="{MIME}sheet.main+xml"/>'
                 f'<Override PartName="/xl/styles.xml" ContentType="{MIME}styles+xml"/>']
        out.writestr("_rels/.rels",f'<Relationships xmlns="{PKG}"><Relationship Id="rId1" Type="{REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        out.writestr("xl/styles.xml", styles())
        for i, table in enumerate(tables(run),1):
            name = table[0]
            file = f"worksheets/sheet{i}.xml"
            out.writestr("xl/"+file, sheet(*table))
            book.append(f'<sheet name="{name}" sheetId="{i}" r:id="rId{i}"/>')
            links.append(f'<Relationship Id="rId{i}" Type="{REL}/worksheet" Target="{file}"/>')
            types.append(f'<Override PartName="/xl/{file}" ContentType="{MIME}worksheet+xml"/>')
        out.writestr("xl/workbook.xml", ''.join(book)+'</sheets></workbook>')
        out.writestr("xl/_rels/workbook.xml.rels", ''.join(links)+'</Relationships>')
        out.writestr("[Content_Types].xml", ''.join(types)+'</Types>')


def export(run, directory):
    atomic(directory/"Density.xlsx", lambda path: write_report(run, path))
