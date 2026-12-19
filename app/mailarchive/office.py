"""One allowlist for document conversion, embedded media and reindexing."""
import io
import os
import zipfile

GROUPS={
 "odt":"doc dot docx docm dotx dotm rtf odt ott fodt odm wpd wps sxw pages abw hwp lwp zabw",
 "ods":"xls xlt xlsx xlsm xlsb xltx xltm ods ots fods sxc numbers wk1 wk3 wk4 wks dbf slk dif odc",
 "odp":"ppt pptx pptm pps ppsx ppsm pot potx potm odp otp fodp sxi key",
 "odg":"odg otg fodg sxd pub vsd vsdx vsdm vdx cdr cmx wpg emf wmf svg dxf eps ps svgz odf",
}
TARGET={'.'+ext:kind for kind,group in GROUPS.items() for ext in group.split()}
RULE=r"(p.filename ~* '\.("+ '|'.join(k[1:] for k in TARGET)+r")$' OR p.content_type ~* '(openxmlformats|opendocument|msword|ms-word|ms-excel|ms-powerpoint|ms-publisher|visio|application/rtf)')"
TYPES={'application/msword':'.doc','application/vnd.ms-excel':'.xls','application/vnd.ms-powerpoint':'.ppt','application/rtf':'.rtf','text/rtf':'.rtf'}
for name,ext in [('wordprocessingml.document','docx'),('spreadsheetml.sheet','xlsx'),('presentationml.presentation','pptx')]:
    TYPES["application/vnd.openxmlformats-officedocument."+name]='.'+ext
for name,ext in [('text','odt'),('spreadsheet','ods'),('presentation','odp'),('graphics','odg')]:
    TYPES["application/vnd.oasis.opendocument."+name]='.'+ext


def identify(filename,mime,data):
    if data.startswith(b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'):
        try:
            import olefile
            with olefile.OleFileIO(io.BytesIO(data)) as ole:
                for key,ext in [('WordDocument','.doc'),('Workbook','.xls'),('Book','.xls'),('PowerPoint Document','.ppt'),('VisioDocument','.vsd')]:
                    if ole.exists(key):
                        return ext
        except Exception:
            pass
    if data.startswith(b'PK'):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                for key,ext in [('word/document.xml','.docx'),('xl/workbook.xml','.xlsx'),('xl/workbook.bin','.xlsb'),('ppt/presentation.xml','.pptx'),('visio/document.xml','.vsdx')]:
                    if key in z.NameToInfo:
                        return ext
                if 'mimetype' in z.NameToInfo and z.getinfo('mimetype').file_size<128:
                    typ=z.read('mimetype').decode('ascii','ignore').strip()
                    if typ in TYPES:
                        return TYPES[typ]
        except (ValueError,RuntimeError,OSError,zipfile.BadZipFile):
            pass
    if data.startswith(b'{\\rtf'):
        return '.rtf'
    ext=os.path.splitext(filename or '')[1].lower()
    return ext if ext in TARGET else TYPES.get(mime,'')
