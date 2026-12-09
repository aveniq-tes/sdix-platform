import csv
import codecs
import hashlib
import hmac
import io
import json
import math
import re
import statistics
from array import array
from datetime import date
from apps.intake.models import Artifact
from .models import Finding

MAX_BYTES=20*1024*1024
MAX_ROWS=25000
MAX_COLUMNS=100
MAX_NUMERIC_COLUMNS=25
MAX_FINDINGS=250
EMAIL_RE=re.compile(r'(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b')
PHONE_RE=re.compile(r'(?<!\w)\+?\d[\d\s().-]{7,}\d(?!\w)')

class InspectionError(Exception): pass

def _infer(value):
    if value is None or str(value).strip()=='' : return 'missing'
    text=str(value).strip()
    if text.lower() in {'true','false','yes','no'}: return 'boolean'
    try:
        int(text);return 'integer'
    except ValueError: pass
    try:
        float(text);return 'numeric'
    except ValueError: pass
    try:
        date.fromisoformat(text[:10]);return 'date'
    except ValueError: pass
    return 'text'

def _as_number(value):
    if value is None or str(value).strip()=='' : return None
    try:
        number=float(str(value).strip())
        return number if math.isfinite(number) else None
    except (ValueError,TypeError): return None

def _quartile(values,p):
    if not values: return None
    ordered=sorted(values)
    position=(len(ordered)-1)*p
    lower=int(position);upper=min(lower+1,len(ordered)-1)
    fraction=position-lower
    return ordered[lower]*(1-fraction)+ordered[upper]*fraction

def _finding(code,category,severity,title,description,recommendation='',locator=None,confidence=None):
    return {'code':code,'category':category,'severity':severity,'title':title,'description':description,'recommendation':recommendation,'locator':locator or {},'confidence':confidence}

def _profile(columns,rows,duplicate_rows,source_format):
    findings=[]
    if len(columns)>MAX_COLUMNS: raise InspectionError('column_limit_exceeded')
    seen=set();duplicate_headers=[]
    for index,name in enumerate(columns):
        if not str(name).strip(): findings.append(_finding('schema.empty_header','schema','medium','Empty column name','A column has no header name.','Assign a stable descriptive name.',{'column_index':index}))
        if name in seen: duplicate_headers.append(name)
        seen.add(name)
    if duplicate_headers: findings.append(_finding('schema.duplicate_headers','schema','high','Duplicate column headers','Duplicate headers may cause ambiguous field mapping.','Rename duplicated headers.',{'columns':duplicate_headers[:30]}))
    schema=[];missing_total=0;pii_summary={};numeric_columns={};numeric_profiled=0
    for column_index,column in enumerate(columns):
        values=[row[column_index] if column_index<len(row) else None for row in rows]
        missing=sum(value is None or str(value).strip()=='' for value in values)
        missing_total+=missing
        types={}
        numbers=[]
        emails=0;phones=0;first_email_row=None;first_phone_row=None
        for row_index,value in enumerate(values, start=2 if source_format=='csv' else 1):
            inferred=_infer(value);types[inferred]=types.get(inferred,0)+1
            number=_as_number(value)
            if number is not None: numbers.append(number)
            text=str(value or '')
            if EMAIL_RE.search(text): emails+=1;first_email_row=first_email_row or row_index
            if ('phone' in str(column).lower() or 'mobile' in str(column).lower() or 'contact' in str(column).lower()) and PHONE_RE.search(text): phones+=1;first_phone_row=first_phone_row or row_index
        nonmissing={k:v for k,v in types.items() if k!='missing'}
        inferred_type=max(nonmissing,key=nonmissing.get) if nonmissing else 'unknown'
        schema.append({'name':str(column),'inferred_type':inferred_type,'type_counts':types,'missing_count':missing,'missing_ratio':round(missing/len(rows),4) if rows else 0})
        if missing and rows and missing/len(rows)>=0.5:
            findings.append(_finding('quality.high_missingness','data_quality','medium','High missingness',f'{missing} of {len(rows)} values are missing in this field.','Review whether this field is required or consistently collected.',{'column':str(column),'column_index':column_index}))
        if len(nonmissing)>1 and inferred_type in {'integer','numeric','date','boolean'}:
            findings.append(_finding('quality.mixed_types','data_quality','medium','Mixed value types',f'This field contains multiple inferred types: {nonmissing}.','Review type consistency and documented conversion rules.',{'column':str(column),'column_index':column_index}))
        if emails:
            pii_summary['email']=pii_summary.get('email',0)+emails
            findings.append(_finding('privacy.email_pattern','privacy','high','Email-like values detected',f'{emails} values match an email pattern. Raw values are intentionally omitted.','Review privacy basis, access controls, and minimization.',{'column':str(column),'column_index':column_index,'first_row':first_email_row}))
        if phones:
            pii_summary['phone']=pii_summary.get('phone',0)+phones
            findings.append(_finding('privacy.phone_pattern','privacy','medium','Phone-like values detected',f'{phones} values match a phone pattern. Raw values are intentionally omitted.','Review privacy basis, access controls, and minimization.',{'column':str(column),'column_index':column_index,'first_row':first_phone_row}))
        if numbers and numeric_profiled<MAX_NUMERIC_COLUMNS:
            numeric_profiled+=1
            stats={'count':len(numbers),'min':min(numbers),'max':max(numbers),'mean':round(statistics.fmean(numbers),6),'median':round(statistics.median(numbers),6)}
            numeric_columns[str(column)]=stats
            q1=_quartile(numbers,0.25);q3=_quartile(numbers,0.75);iqr=q3-q1
            if iqr>=0:
                low=q1-1.5*iqr;high=q3+1.5*iqr
                outliers=[(i+2 if source_format=='csv' else i+1,v) for i,v in enumerate(values) if (n:=_as_number(v)) is not None and ((n<low or n>high) if iqr>0 else (n<q1 or n>q3))]
                if outliers:
                    findings.append(_finding('statistics.iqr_outliers','statistical','low','Potential numeric outliers',f'{len(outliers)} values fall outside the 1.5×IQR range. This is a statistical flag, not proof of error.','Review context and collection conditions before changing any values.',{'column':str(column),'column_index':column_index,'rows':[row for row,_ in outliers[:20]],'bounds':[round(low,6),round(high,6)]},0.7))
    summary={'format':source_format,'record_count':len(rows),'column_count':len(columns),'missing_value_count':missing_total,'duplicate_row_count':duplicate_rows,'schema':schema,'numeric_summary':numeric_columns,'sensitive_pattern_counts':pii_summary}
    return summary,findings

def _csv_pass(source, initialize, expected_columns=None):
    source.seek(0)
    text_stream=io.TextIOWrapper(source,encoding='utf-8-sig',newline='')
    try:
        reader=csv.reader(text_stream,strict=True)
        columns=next(reader,None)
        if columns is None: raise InspectionError('empty_csv')
        if len(columns)>MAX_COLUMNS: raise InspectionError('column_limit_exceeded')
        if expected_columns is not None and columns!=expected_columns: raise InspectionError('csv_parse_error')
        process_row=initialize(columns)
        row_count=0
        for row in reader:
            if row_count>=MAX_ROWS: raise InspectionError('record_limit_exceeded')
            if len(row)>MAX_COLUMNS: raise InspectionError('column_limit_exceeded')
            if len(row)>len(columns): raise InspectionError('csv_row_width_mismatch')
            process_row(row,row_count)
            row_count+=1
        return columns,row_count
    except UnicodeDecodeError:
        raise InspectionError('invalid_utf8') from None
    except csv.Error:
        raise InspectionError('csv_parse_error') from None
    finally:
        text_stream.detach()

def _quartile_sorted(ordered,p):
    if not ordered: return None
    position=(len(ordered)-1)*p
    lower=int(position);upper=min(lower+1,len(ordered)-1)
    fraction=position-lower
    return ordered[lower]*(1-fraction)+ordered[upper]*fraction

def _median_sorted(ordered):
    middle=len(ordered)//2
    if len(ordered)%2: return ordered[middle]
    return (ordered[middle-1]+ordered[middle])/2

def _profile_csv(source):
    column_types=[];missing_counts=[];email_counts=[];phone_counts=[]
    first_email_rows=[];first_phone_rows=[];numeric_present=[];seen_rows=set()
    numeric_values={};numeric_rows={}
    duplicate_rows=0

    def initialize(columns):
        column_types.extend({} for _ in columns)
        missing_counts.extend(0 for _ in columns)
        email_counts.extend(0 for _ in columns)
        phone_counts.extend(0 for _ in columns)
        first_email_rows.extend(None for _ in columns)
        first_phone_rows.extend(None for _ in columns)
        numeric_present.extend(False for _ in columns)
        for column_index in range(min(len(columns),MAX_NUMERIC_COLUMNS)):
            numeric_values[column_index]=array('d')
            numeric_rows[column_index]=array('I')
        phone_columns=[any(term in str(column).lower() for term in ('phone','mobile','contact')) for column in columns]

        def process_row(row,row_index):
            nonlocal duplicate_rows
            row_key=tuple(row)
            if row_key in seen_rows: duplicate_rows+=1
            else: seen_rows.add(row_key)
            for column_index in range(len(columns)):
                value=row[column_index] if column_index<len(row) else None
                inferred=_infer(value)
                types=column_types[column_index]
                types[inferred]=types.get(inferred,0)+1
                if value is None or str(value).strip()=='': missing_counts[column_index]+=1
                number=_as_number(value)
                if number is not None:
                    numeric_present[column_index]=True
                    if column_index<MAX_NUMERIC_COLUMNS:
                        numeric_values[column_index].append(number)
                        numeric_rows[column_index].append(row_index)
                text=str(value or '')
                if EMAIL_RE.search(text):
                    email_counts[column_index]+=1
                    first_email_rows[column_index]=first_email_rows[column_index] or row_index+2
                if phone_columns[column_index] and PHONE_RE.search(text):
                    phone_counts[column_index]+=1
                    first_phone_rows[column_index]=first_phone_rows[column_index] or row_index+2
        return process_row

    columns,record_count=_csv_pass(source,initialize)
    numeric_indexes=[index for index,present in enumerate(numeric_present) if present][:MAX_NUMERIC_COLUMNS]
    additional_numeric_indexes=[index for index in numeric_indexes if index>=MAX_NUMERIC_COLUMNS]
    for column_index in additional_numeric_indexes:
        numeric_values[column_index]=array('d')
        numeric_rows[column_index]=array('I')

    def initialize_numeric(columns):
        def process_row(row,row_index):
            for column_index in additional_numeric_indexes:
                value=row[column_index] if column_index<len(row) else None
                number=_as_number(value)
                if number is not None:
                    numeric_values[column_index].append(number)
                    numeric_rows[column_index].append(row_index)
        return process_row

    if additional_numeric_indexes:
        _csv_pass(source,initialize_numeric,expected_columns=columns)

    findings=[]
    seen_headers=set();duplicate_headers=[]
    for index,name in enumerate(columns):
        if not str(name).strip(): findings.append(_finding('schema.empty_header','schema','medium','Empty column name','A column has no header name.','Assign a stable descriptive name.',{'column_index':index}))
        if name in seen_headers: duplicate_headers.append(name)
        seen_headers.add(name)
    if duplicate_headers: findings.append(_finding('schema.duplicate_headers','schema','high','Duplicate column headers','Duplicate headers may cause ambiguous field mapping.','Rename duplicated headers.',{'columns':duplicate_headers[:30]}))

    schema=[];missing_total=0;pii_summary={};numeric_columns={}
    for column_index,column in enumerate(columns):
        types=column_types[column_index]
        missing=missing_counts[column_index]
        missing_total+=missing
        nonmissing={key:value for key,value in types.items() if key!='missing'}
        inferred_type=max(nonmissing,key=nonmissing.get) if nonmissing else 'unknown'
        schema.append({'name':str(column),'inferred_type':inferred_type,'type_counts':types,'missing_count':missing,'missing_ratio':round(missing/record_count,4) if record_count else 0})
        if missing and record_count and missing/record_count>=0.5:
            findings.append(_finding('quality.high_missingness','data_quality','medium','High missingness',f'{missing} of {record_count} values are missing in this field.','Review whether this field is required or consistently collected.',{'column':str(column),'column_index':column_index}))
        if len(nonmissing)>1 and inferred_type in {'integer','numeric','date','boolean'}:
            findings.append(_finding('quality.mixed_types','data_quality','medium','Mixed value types',f'This field contains multiple inferred types: {nonmissing}.','Review type consistency and documented conversion rules.',{'column':str(column),'column_index':column_index}))
        emails=email_counts[column_index]
        if emails:
            pii_summary['email']=pii_summary.get('email',0)+emails
            findings.append(_finding('privacy.email_pattern','privacy','high','Email-like values detected',f'{emails} values match an email pattern. Raw values are intentionally omitted.','Review privacy basis, access controls, and minimization.',{'column':str(column),'column_index':column_index,'first_row':first_email_rows[column_index]}))
        phones=phone_counts[column_index]
        if phones:
            pii_summary['phone']=pii_summary.get('phone',0)+phones
            findings.append(_finding('privacy.phone_pattern','privacy','medium','Phone-like values detected',f'{phones} values match a phone pattern. Raw values are intentionally omitted.','Review privacy basis, access controls, and minimization.',{'column':str(column),'column_index':column_index,'first_row':first_phone_rows[column_index]}))
        if column_index in numeric_indexes:
            values=numeric_values[column_index]
            ordered=sorted(values)
            numeric_columns[str(column)]={'count':len(values),'min':ordered[0],'max':ordered[-1],'mean':round(statistics.fmean(values),6),'median':round(_median_sorted(ordered),6)}
            q1=_quartile_sorted(ordered,0.25);q3=_quartile_sorted(ordered,0.75);iqr=q3-q1
            if iqr>=0:
                low=q1-1.5*iqr;high=q3+1.5*iqr
                outliers=[(row_index+2,value) for value,row_index in zip(values,numeric_rows[column_index]) if ((value<low or value>high) if iqr>0 else (value<q1 or value>q3))]
                if outliers:
                    findings.append(_finding('statistics.iqr_outliers','statistical','low','Potential numeric outliers',f'{len(outliers)} values fall outside the 1.5×IQR range. This is a statistical flag, not proof of error.','Review context and collection conditions before changing any values.',{'column':str(column),'column_index':column_index,'rows':[row for row,_ in outliers[:20]],'bounds':[round(low,6),round(high,6)]},0.7))

    summary={'format':'csv','record_count':record_count,'column_count':len(columns),'missing_value_count':missing_total,'duplicate_row_count':duplicate_rows,'schema':schema,'numeric_summary':numeric_columns,'sensitive_pattern_counts':pii_summary}
    return summary,findings,duplicate_rows

class _CsvWidthScanner:
    def __init__(self):
        self.preamble=bytearray()
        self.started=False
        self.in_quotes=False
        self.quote_pending=False
        self.at_field_start=True
        self.fields_in_row=1
        self.too_wide=False

    def feed(self,chunk):
        if not self.started:
            needed=3-len(self.preamble)
            self.preamble.extend(chunk[:needed])
            chunk=chunk[needed:]
            if len(self.preamble)<3: return
            if self.preamble!=b'\xef\xbb\xbf': chunk=bytes(self.preamble)+chunk
            self.preamble.clear()
            self.started=True
        offset=0
        while offset<len(chunk) and not self.too_wide:
            if self.quote_pending:
                if chunk[offset]==ord('"'):
                    self.quote_pending=False
                    offset+=1
                    continue
                self.quote_pending=False
                self.in_quotes=False
            if self.in_quotes:
                quote=chunk.find(b'"',offset)
                if quote<0: return
                self.quote_pending=True
                offset=quote+1
                continue

            quote=chunk.find(b'"',offset)
            carriage_return=chunk.find(b'\r',offset)
            line_feed=chunk.find(b'\n',offset)
            boundaries=[index for index in (quote,carriage_return,line_feed) if index>=0]
            boundary=min(boundaries) if boundaries else len(chunk)
            segment=chunk[offset:boundary]
            if segment:
                self.fields_in_row+=segment.count(b',')
                self.at_field_start=segment[-1:]==b','
                if self.fields_in_row>MAX_COLUMNS:
                    self.too_wide=True
                    return
            if boundary==len(chunk): return

            char=chunk[boundary]
            offset=boundary+1
            if char==ord('"'):
                if self.at_field_start: self.in_quotes=True
                else: self.at_field_start=False
            else:
                self.fields_in_row=1
                self.at_field_start=True

def _verified_csv_source(artifact):
    source=io.BytesIO()
    digest=hashlib.sha256();byte_count=0;width_scanner=_CsvWidthScanner()
    utf8_decoder=codecs.getincrementaldecoder('utf-8-sig')();invalid_utf8=False
    try:
        with artifact.file.open('rb') as raw:
            while byte_count<=MAX_BYTES:
                chunk=raw.read(min(64*1024,MAX_BYTES+1-byte_count))
                if not chunk: break
                byte_count+=len(chunk)
                digest.update(chunk)
                width_scanner.feed(chunk)
                if not invalid_utf8:
                    try: utf8_decoder.decode(chunk,final=False)
                    except UnicodeDecodeError: invalid_utf8=True
                source.write(chunk)
                if byte_count>MAX_BYTES: break
        if byte_count!=artifact.byte_size: raise InspectionError('artifact_size_mismatch')
        if byte_count>MAX_BYTES: raise InspectionError('inspection_size_limit_exceeded')
        verified_digest=digest.hexdigest()
        if not hmac.compare_digest(verified_digest,artifact.checksum_sha256.lower()): raise InspectionError('artifact_checksum_mismatch')
        if not invalid_utf8:
            try: utf8_decoder.decode(b'',final=True)
            except UnicodeDecodeError: invalid_utf8=True
        if invalid_utf8: raise InspectionError('invalid_utf8')
        if width_scanner.too_wide: raise InspectionError('column_limit_exceeded')
        source.seek(0)
        return source,verified_digest,byte_count
    except Exception:
        source.close()
        raise

def inspect_artifact(artifact):
    if artifact.state!=Artifact.State.CLEAN: raise InspectionError('artifact_not_scanner_clean')
    if artifact.byte_size>MAX_BYTES: raise InspectionError('inspection_size_limit_exceeded')
    if artifact.detected_format=='csv':
        source,digest,byte_count=_verified_csv_source(artifact)
        try:
            summary,findings,duplicates=_profile_csv(source)
        finally:
            source.close()
        summary['verified_sha256']=digest
        summary['verified_byte_size']=byte_count
        summary['verified_storage_key']=artifact.file.name
    elif artifact.detected_format=='json':
        with artifact.file.open('rb') as raw:
            content=raw.read(MAX_BYTES+1)
        if len(content)!=artifact.byte_size: raise InspectionError('artifact_size_mismatch')
        digest=hashlib.sha256(content).hexdigest()
        if not hmac.compare_digest(digest,artifact.checksum_sha256.lower()): raise InspectionError('artifact_checksum_mismatch')
        if len(content)>MAX_BYTES: raise InspectionError('inspection_size_limit_exceeded')
        try: payload=json.loads(content.decode('utf-8-sig'))
        except (ValueError,UnicodeDecodeError,RecursionError): raise InspectionError('json_parse_error')
        if isinstance(payload,list): records=payload
        elif isinstance(payload,dict) and isinstance(payload.get('records'),list): records=payload['records']
        elif isinstance(payload,dict) and isinstance(payload.get('data'),list): records=payload['data']
        else: raise InspectionError('json_records_not_found')
        if len(records)>MAX_ROWS: raise InspectionError('record_limit_exceeded')
        if records and not all(isinstance(item,dict) for item in records): raise InspectionError('json_records_must_be_objects')
        columns=[]
        for item in records:
            for key in item:
                if key not in columns: columns.append(key)
                if len(columns)>MAX_COLUMNS: raise InspectionError('column_limit_exceeded')
        rows=[[item.get(column) for column in columns] for item in records]
        seen=set();duplicates=0
        for row in rows:
            key=json.dumps(row,sort_keys=True,ensure_ascii=False,default=str)
            if key in seen: duplicates+=1
            else: seen.add(key)
        summary,findings=_profile(columns,rows,duplicates,artifact.detected_format)
        summary['verified_sha256']=digest
        summary['verified_byte_size']=len(content)
        summary['verified_storage_key']=artifact.file.name
    else:
        with artifact.file.open('rb') as raw:
            content=raw.read(MAX_BYTES+1)
        if len(content)!=artifact.byte_size: raise InspectionError('artifact_size_mismatch')
        digest=hashlib.sha256(content).hexdigest()
        if not hmac.compare_digest(digest,artifact.checksum_sha256.lower()): raise InspectionError('artifact_checksum_mismatch')
        if len(content)>MAX_BYTES: raise InspectionError('inspection_size_limit_exceeded')
        raise InspectionError('unsupported_format')
    if duplicates:
        findings.append(_finding('quality.duplicate_rows','data_quality','medium','Duplicate rows detected',f'{duplicates} records are exact duplicates.','Review whether duplicates are expected or indicate repeated collection.',{'duplicate_count':duplicates}))
    if summary['record_count']==0:
        findings.append(_finding('quality.empty_dataset','data_quality','high','No records found','The dataset contains headers but no data records.','Confirm the dataset export or collection completed.'))
    return summary,findings[:MAX_FINDINGS]
