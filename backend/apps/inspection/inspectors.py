import csv
import hashlib
import hmac
import io
import json
import math
import re
import statistics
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

def inspect_artifact(artifact):
    if artifact.state!=Artifact.State.CLEAN: raise InspectionError('artifact_not_scanner_clean')
    if artifact.byte_size>MAX_BYTES: raise InspectionError('inspection_size_limit_exceeded')
    with artifact.file.open('rb') as raw:
        content=raw.read(MAX_BYTES+1)
    if len(content)!=artifact.byte_size:
        raise InspectionError('artifact_size_mismatch')
    digest=hashlib.sha256(content).hexdigest()
    if not hmac.compare_digest(digest,artifact.checksum_sha256.lower()):
        raise InspectionError('artifact_checksum_mismatch')
    if len(content)>MAX_BYTES: raise InspectionError('inspection_size_limit_exceeded')
    if artifact.detected_format=='csv':
        try: text=content.decode('utf-8-sig')
        except UnicodeDecodeError: raise InspectionError('invalid_utf8')
        try:
            rows_iter=csv.reader(io.StringIO(text),strict=True)
            header=next(rows_iter,None)
            if header is None: raise InspectionError('empty_csv')
            columns=header
            rows=[]
            for row in rows_iter:
                if len(rows)>=MAX_ROWS: raise InspectionError('record_limit_exceeded')
                rows.append(row)
        except csv.Error: raise InspectionError('csv_parse_error')
    elif artifact.detected_format=='json':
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
    else: raise InspectionError('unsupported_format')
    if len(columns)>MAX_COLUMNS: raise InspectionError('column_limit_exceeded')
    seen=set();duplicates=0
    for row in rows:
        key=json.dumps(row,sort_keys=True,ensure_ascii=False,default=str)
        if key in seen: duplicates+=1
        else: seen.add(key)
    summary,findings=_profile(columns,rows,duplicates,artifact.detected_format)
    summary['verified_sha256']=digest
    summary['verified_byte_size']=len(content)
    summary['verified_storage_key']=artifact.file.name
    if duplicates:
        findings.append(_finding('quality.duplicate_rows','data_quality','medium','Duplicate rows detected',f'{duplicates} records are exact duplicates.','Review whether duplicates are expected or indicate repeated collection.',{'duplicate_count':duplicates}))
    if not rows:
        findings.append(_finding('quality.empty_dataset','data_quality','high','No records found','The dataset contains headers but no data records.','Confirm the dataset export or collection completed.'))
    return summary,findings[:MAX_FINDINGS]
