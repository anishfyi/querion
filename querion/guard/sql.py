"""Decides whether a query may run. Only one plain read of known tables passes.

The text is parsed, never searched for bad words, so `select comment from tickets` is
fine and `select pg_terminate_backend(1)` is not. Only parts of SQL that stand on a list
may be used; what the parser learns tomorrow is refused until somebody has looked at it.

What runs is written again from the parsed tree, without comments and hints. On the way,
every table gets the exact name that the source gave it, so the database can't find
another one. A table with hidden columns becomes a subquery with only the open ones, so
no star, row or position can reach the rest.

This is the first layer. The source's read-only session is the second, and a login
without write permission is the third.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

MAX_LENGTH = 20_000


class Refused(ValueError):
    """The query may not run. The message tells the model or a person what to change."""


@dataclass
class Checked:
    sql: str                                        # what to run
    tables: list[str] = field(default_factory=list)  # known names it reads


@dataclass
class Known:
    """What one person may read of a table. Without `columns` the whole table is open."""

    columns: Sequence[str] | None = None            # the open columns, exactly as the database keeps them
    hidden: Iterable[str] = ()                      # the others, only for a clear message


# Anything that changes something, or leaves the world of tables. The list of allowed parts below decides; this one is for the words.
_NEVER: tuple[type[exp.Expression], ...] = (
    exp.DDL, exp.DML, exp.Alter, exp.Analyze, exp.Attach, exp.Block, exp.Cache, exp.Command, exp.Comment, exp.Commit, exp.Declare,
    exp.Describe, exp.Detach, exp.DirectoryStage, exp.Drop, exp.Execute, exp.Export, exp.Get, exp.Grant, exp.IfBlock, exp.Into, exp.Kill,
    exp.LoadData, exp.Lock, exp.Pragma, exp.Put, exp.Refresh, exp.Revoke, exp.Rollback, exp.Set, exp.Show, exp.Summarize, exp.Transaction,
    exp.TruncateTable, exp.Uncache, exp.Use, exp.WhileBlock,
    # Values that come from the server or the session instead of from data.
    exp.Parameter, exp.SessionParameter, exp.Placeholder,
    # Functions with a side effect, a bill of their own, or a way out of the database.
    exp.AIAgg, exp.AIClassify, exp.AIEmbed, exp.AIForecast, exp.AIGenerate, exp.AISimilarity, exp.AISummarizeAgg, exp.CurrentIpAddress,
    exp.GenerateEmbedding, exp.GenerateTable, exp.GenerateText, exp.MLForecast, exp.MLTranslate, exp.NextValueFor, exp.OpenJSON, exp.Predict,
    exp.ReadCSV, exp.ReadParquet, exp.Secret, exp.ToFile, exp.XMLTable,
)

# Functions the parser has no class for, but that only calculate.
_CALCULATES = frozenset("""
    abs acos asin atan atan2 cbrt ceil ceiling cos cosh cot degrees div exp floor gcd lcm ln log log10 log2 mod pi pow power radians round
    sign sin sinh sqrt tan tanh trunc truncate width_bucket factorial isnan isinf isfinite is_nan is_inf
    avg count countif count_if max min sum stddev stddev_pop stddev_samp var_pop var_samp variance corr covar_pop covar_samp mode median
    percentile_cont percentile_disc quantile quantile_cont quantile_disc approx_quantile approx_count_distinct approx_quantiles
    regr_slope regr_intercept regr_r2 regr_count regr_avgx regr_avgy regr_sxx regr_syy regr_sxy bool_and bool_or every any_value arg_max arg_min
    max_by min_by argmax argmin first last string_agg group_concat listagg array_agg list sumif avgif countdistinct uniq uniqexact
    uniqcombined uniqhll12 quantileexact quantiles quantiletiming topk sumorzero sumornull avgornull grouparray groupuniqarray product fsum favg
    kahan_sum geomean geometric_mean skewness kurtosis entropy mad histogram
    row_number rank dense_rank ntile lag lead first_value last_value nth_value cume_dist percent_rank ratio_to_report grouping grouping_id
    coalesce nullif ifnull nvl nvl2 isnull if iif iff decode greatest least zeroifnull nullifzero case choose multiif tonullable assumenotnull
    lower upper initcap trim ltrim rtrim btrim length len char_length character_length octet_length bit_length left right substr substring
    substring_index position strpos instr locate charindex replace translate reverse repeat lpad rpad concat concat_ws split split_part
    string_split str_split string_to_array regexp_replace regexp_matches regexp_match regexp_extract regexp_extract_all regexp_substr
    regexp_like regexp_count regexp_instr regexp_split_to_array regexp_contains starts_with ends_with startswith endswith contains format
    to_char to_number to_varchar ascii chr char unicode md5 sha256 levenshtein editdistance soundex jaro_similarity jaro_winkler_similarity
    quote_literal quote_ident space stuff strcmp field elt patindex string normalize unaccent overlay
    now today yesterday current_date current_time current_timestamp localtime localtimestamp getdate getutcdate sysdate sysdatetime
    sysutcdatetime utc_timestamp utc_date curdate curtime clock_timestamp statement_timestamp transaction_timestamp
    date date_add date_sub date_diff datediff dateadd date_part datepart datename date_trunc datetrunc date_bin time_bucket extract year
    quarter month week day hour minute second dayofweek dayofmonth dayofyear weekofyear weekday yearweek isoweek isodow isoyear epoch
    epoch_ms dayname monthname last_day eomonth make_date make_time make_timestamp make_timestamptz make_interval age to_date to_timestamp
    to_timestamp_ntz to_timestamp_tz to_time timestamp timestamp_add timestamp_sub timestamp_diff timestamp_trunc timestampadd timestampdiff
    timestamp_seconds timestamp_millis timestamp_micros datetime datetime_add datetime_sub datetime_diff datetime_trunc from_unixtime
    unix_timestamp str_to_date date_format time_format strftime strptime julianday unixepoch convert_timezone convert_tz timezone
    format_date format_datetime format_timestamp parse_date parse_datetime parse_timestamp add_months months_between next_day
    justify_days justify_hours justify_interval isdate try_strptime datefromparts from_utc_timestamp to_utc_timestamp switchoffset
    todatetimeoffset tostartofday tostartofweek tostartofmonth tostartofquarter tostartofyear tostartofhour tostartofminute
    tostartofinterval tomonday toyear toquarter tomonth toweek tohour tominute todayofweek todayofmonth todayofyear toyyyymm toyyyymmdd
    toisoweek toisoyear todate todate32 todatetime todatetime64 totimezone tounixtimestamp formatdatetime parsedatetimebesteffort adddays
    addweeks addmonths addquarters addyears subtractdays subtractweeks subtractmonths subtractyears datename
    cast try_cast safe_cast convert try_convert try_to_number try_to_decimal try_to_date try_to_timestamp to_decimal to_numeric to_double
    to_boolean to_json to_jsonb todecimal32 todecimal64 todecimal128 tofloat32 tofloat64 toint8 toint16 toint32 toint64 touint8 touint16
    touint32 touint64 tostring safe_divide safe_multiply safe_add safe_subtract
    json_extract json_extract_path json_extract_path_text jsonb_extract_path jsonb_extract_path_text json_extract_string json_extract_scalar
    json_value json_query json_array_length jsonb_array_length json_typeof jsonb_typeof json_unquote json_length json_contains json_keys
    json_type json_valid isjson json_build_object jsonb_build_object json_build_array jsonb_build_array json_agg jsonb_agg json_object_agg
    jsonb_object_agg json_object json_array jsonb_path_query_first jsonextractstring jsonextractint jsonextractfloat jsonextractbool
    jsonextractraw json_each json_each_text jsonb_each jsonb_each_text json_array_elements json_array_elements_text jsonb_array_elements
    jsonb_array_elements_text parse_json try_parse_json get_path get
    array array_length cardinality array_contains array_position array_to_string array_append array_cat array_distinct array_size list_value
    list_contains list_sum list_avg list_sort list_distinct list_aggregate array_construct array_remove array_slice has arrayjoin arraysum
    arraymap arrayfilter arrayelement struct_pack struct_extract row map map_keys map_values
    generate_series generate_date_array generate_timestamp_array generate_array range unnest flatten explode posexplode sequence numbers
    lateral values date_range regexp_split_to_table string_to_table
    hash farm_fingerprint cityhash64 md5_hex checksum bitand bitor bitxor num_nonnulls num_nulls
    st_distance st_x st_y st_point st_dwithin
    row_to_json
""".split())

# Functions that the parser knows by a class of its own and that only calculate, beside those with a name from the list above.
_TYPED = frozenset("""
    Acosh And ApproxPercentileAccumulate ApproxPercentileCombine ApproxPercentileEstimate ApproxTopK ApproxTopKAccumulate ApproxTopKCombine
    ApproxTopKEstimate ApproxTopSum ApproximateSimilarity ArrayAll ArrayAny ArrayCompact ArrayConcatAgg ArrayConstructCompact ArrayContainedBy
    ArrayContainsAll ArrayExcept ArrayFilter ArrayFirst ArrayInsert ArrayIntersect ArrayLast ArrayMax ArrayMin ArrayOverlaps ArrayPrepend
    ArrayRemoveAt ArrayReverse ArraySort ArraySum ArrayUnion ArrayUnionAgg ArrayUniqueAgg ArraysZip Asinh Atanh Base64DecodeBinary
    Base64DecodeString Base64Encode BitmapBitPosition BitmapBucketNumber BitmapConstructAgg BitmapCount BitmapOrAgg BitwiseAndAgg BitwiseCount
    BitwiseOrAgg BitwiseXorAgg Booland Boolnot Boolor BoolxorAgg ByteLength CastToStrType CheckJson CityHash64 CodePointsToBytes
    CodePointsToString Collate Collation Columns ConnectByRoot ConvertToCharset CosineDistance Coth Csc Csch CurrentDatetime
    CurrentTimestampLTZ CurrentTimezone DateFromUnixDate DateStrToDate DateToDateStr DateToDi DecodeCase DiToDate DotProduct Encode EqualNull
    EuclideanDistance Exists ExplodingGenerateSeries FindInSet Float64 FromBase FromBase32 FromBase64 FromISO8601Date FromISO8601Timestamp
    FromISO8601TimestampNanos FromJson GapFill GenerateBool GenerateDouble GenerateInt Generator GetExtract GetIgnoreCase Getbit HashAgg Hex
    HexDecodeString Hll IeeeDivide Inline Int64 IsArray IsAscii IsNullValue JSONArray JSONArrayAgg JSONArrayAppend JSONArrayContains
    JSONArrayInsert JSONBContains JSONBContainsAllTopKeys JSONBContainsAnyTopKeys JSONBContainsTopKey JSONBDeleteAtPath JSONBExists
    JSONBExtract JSONBExtractScalar JSONBObjectAgg JSONBPathExists JSONBool JSONCast JSONExists JSONExtractArray JSONFormat JSONKeysAtDepth
    JSONObject JSONObjectAgg JSONRemove JSONSet JSONStripNulls JSONTable JSONValueArray JarowinklerSimilarity LaxBool LaxFloat64 LaxInt64
    LaxString LowerHex MD5Digest MD5NumberLower64 MD5NumberUpper64 ManhattanDistance MapCat MapContainsKey MapDelete MapFromEntries MapInsert
    MapPick MapSize MatchAgainst Minhash MinhashCombine Nanvl Negative Normal NumberToStr ObjectAgg ObjectInsert ObjectTransform Or Pad
    ParseBignumeric ParseIp ParseNumeric ParseTime ParseUrl PosexplodeOuter PreviousDay Rand Randn Randstr RangeBucket RangeN Reduce RegDomain
    RegexpFullMatch RegexpILike RegexpSplit RegrValx RegrValy Rint RtrimmedLength SHA SHA1Digest SHA2 SHA2Digest SafeConvertBytesToString
    SafeFunc SafeNegate Sec Sech Seq1 Seq2 Seq4 Seq8 Shuffle SoundexP123 SplitToTable StGeogFromGeoJson StGeogPoint Stack StandardHash StarMap
    StrPosition StrToMap StrToTime StrToUnix StripNullValue Strtok StrtokSplitToTable StrtokToArray Struct Systimestamp Time TimeAdd TimeDiff
    TimeFromParts TimeSlice TimeStrToDate TimeStrToTime TimeStrToUnix TimeSub TimeToStr TimeToTimeStr TimeToUnix TimeTrunc TimestampFromParts
    TimestampLtzFromParts TimestampTzFromParts ToArray ToBase32 ToBase64 ToBinary ToCodePoints ToDays ToDecfloat ToMap ToVariant Transform Try
    TryBase64DecodeBinary TryBase64DecodeString TryHexDecodeBinary TryHexDecodeString TryToDecfloat TsOrDiToDi TsOrDsAdd TsOrDsDiff
    TsOrDsToDate TsOrDsToDateStr TsOrDsToDatetime TsOrDsToTime TsOrDsToTimestamp Typeof Unhex Uniform UnixDate UnixMicros UnixMillis
    UnixSeconds UnixToStr UnixToTime UnixToTimeStr UtcTime Uuid VarMap WeekStart WeightString Xor YearOfWeek YearOfWeekIso ZipWith Zipf
    _ExplodeOuter
""".split())

# The parts of a SELECT that aren't functions.
_PARTS = frozenset("""
    Add Adjacent Alias Aliases All Any AtIndex AtTimeZone Between BitString BitwiseAnd BitwiseLeftShift BitwiseNot BitwiseOr BitwiseRightShift
    BitwiseXor Boolean Bracket ByteString CTE CaseStatement Cluster Column ColumnDef Comprehension Connect Cube DPipe DataType DataTypeParam
    Distance DistanceNd Distinct Distribute Div Dot EQ Escape Except ExtendsLeft ExtendsRight Fetch Filter Final ForClause ForIn FormatJson
    From FromTimeZone GT GTE Glob Group GroupingSets Having HavingMax HexString HistoricalData ILike Identifier IgnoreNulls In
    IntDiv Intersect Interval IntervalSpan Introducer Is JSON JSONColumnDef JSONExtractQuote JSONKeyValue JSONPath
    JSONPathFilter JSONPathKey JSONPathRecursive JSONPathRoot JSONPathScript JSONPathSelector JSONPathSlice JSONPathSubscript JSONPathUnion
    JSONPathWildcard JSONSchema JSONValue Join JoinHint Kwarg LT LTE Lambda Lateral Like Limit LimitOptions Literal MatchRecognize
    MatchRecognizeMeasure Mod Mul NEQ National Neg NestedJSONSelect Not Null NullSafeEQ NullSafeNEQ Offset OnCondition Order Ordered
    OverflowTruncateBehavior Overlaps Paren Partition PartitionByExcluding Pivot PivotAlias PivotAny PositionalColumn PreWhere Prior PropertyEQ
    PseudoType Pseudocolumn Qualify RawString RespectNulls Rollup ScopeResolution Select SimilarTo Slice Sort Star Sub Subquery Table
    TableAlias TableColumn TableFromRows TableSample Tuple UnicodeString Union UnpivotColumns Values Var Variadic Version When Where Window
    WindowSpec With WithFill WithOperator WithinGroup
""".split())

# How a table may be named. Its columns, sample and moment in time stay inside the subquery, if there is one.
_OF_TABLE = {"this", "db", "catalog", "alias", "laterals", "joins", "pivots", "sample", "when", "version", "system_time", "only", "ordinality"}
_BESIDE = ("joins", "laterals", "pivots")

_DEFAULT_SCHEMAS = {"public", "main", "dbo", "default"}
_SYSTEM = re.compile(r"^(pg_|sqlite_|duckdb_|pragma_|information_schema|sys|svv_|svl_|stl_|stv_|all_|dba_|user_|v\$|dual$)")


def _fail(message: str) -> Refused:
    return Refused(message)


def check(
    sql: str, dialect: str, known: Iterable[str] | Mapping[str, Known], *, taken: Iterable[str] = (), functions: Iterable[str] = (),
    strict: bool = False,
) -> Checked:
    """Return the query to run, or raise Refused.

    known      the tables this person may read, as the source names them
    taken      every table of the source, also those this person may not know of
    functions  the owner's own database functions that are safe to call
    strict     refuse a query that only names a hidden column, for texts that the person would read
    """
    tables = dict(known) if isinstance(known, Mapping) else {name: Known() for name in known}
    tree = _one_read(sql, dialect)
    allowed = _CALCULATES | {f.lower() for f in functions}
    for node in list(tree.find_all(exp.Hint, exp.WithTableHint, exp.IndexTableHint)):
        node.pop()                                  # advice to the database, such as which locks to take
    for node in tree.walk():
        _part(node, dialect, allowed)
    names = _Names(tables)
    real: list[tuple[exp.Table, str]] = []
    made: list[tuple[exp.Table, exp.CTE]] = []
    for table in tree.find_all(exp.Table):
        found = _table(table, names, allowed)
        if isinstance(found, exp.CTE):
            made.append((table, found))
        elif found:
            real.append((table, found))
    _say_hidden(tree, real, tables, strict)
    _own_names(tree, made, {*tables, *taken}, dialect)
    _short_columns(tree, real, names)
    for table, name in real:
        _point(table, name, tables[name], dialect)
    try:
        out = tree.sql(dialect=dialect or None, comments=False)
    except (SqlglotError, RecursionError) as exc:
        raise _fail("This query can't be written back safely. Use plainer SQL.") from exc
    return Checked(out, sorted({name for _, name in real}))


def _one_read(sql: str, dialect: str) -> exp.Expression:
    if len(sql) > MAX_LENGTH:
        raise _fail(f"The query is longer than {MAX_LENGTH:,} characters. Split the work into smaller reads.")
    if "\x00" in sql:
        raise _fail("The query holds a character that isn't allowed.")
    try:
        found = [t for t in sqlglot.parse(sql, read=dialect or None) if t is not None and not isinstance(t, exp.Semicolon)]
    except (SqlglotError, RecursionError, ValueError) as exc:
        where = getattr(exc, "errors", None) or [{}]
        near = where[0].get("highlight") or ""
        raise _fail(f"This isn't valid {dialect or 'SQL'}{f', near: {near[:60]}' if near else ''}.") from exc
    if not found:
        raise _fail("There is no query here.")
    if len(found) > 1:
        raise _fail("Send one query at a time.")
    if not isinstance(found[0], exp.Query):
        raise _fail("Only a SELECT is allowed. Querion never changes data.")
    return found[0]


def _name(node: exp.Expression) -> str:
    if isinstance(node, (exp.Parameter, exp.SessionParameter, exp.Placeholder)):
        return "a variable. Write the value itself"
    if isinstance(node, exp.Lock):
        return "a row lock"
    return type(node).__name__.upper()


def _part(node: exp.Expression, dialect: str, allowed: Iterable[str]) -> None:
    """One part of the query, by its kind."""
    kind = type(node)
    if isinstance(node, _NEVER):
        raise _fail(f"Only reading is allowed here, and this query uses {_name(node)}.")
    if isinstance(node, exp.UserDefinedFunction):
        raise _fail("Defining a function isn't allowed.")
    if isinstance(node, (exp.Anonymous, exp.AnonymousAggFunc, exp.ParameterizedAgg)):
        _function(node, allowed)
    elif isinstance(node, exp.Func):
        if kind.__name__ not in _TYPED and not {n.lower() for n in kind.sql_names()} & _CALCULATES:
            raise _fail(f"The function {kind.sql_name().lower()} isn't on the list of functions that only calculate.")
    elif kind.__name__ not in _PARTS:
        raise _fail(f"This query uses {kind.__name__}, and that isn't on the list of things that only read. Use plainer SQL.")
    _size(node)
    if node.args.get("settings") or node.args.get("options") or (node.args.get("format") and isinstance(node, (exp.Query, exp.Table))):
        raise _fail("Leave out FORMAT, SETTINGS and OPTION.")
    if isinstance(node, exp.TableFromRows) and not isinstance(node.this, exp.Func):
        raise _fail("Read from tables by their name only.")                 # TABLE('salaries') would take the name from a text
    if isinstance(node, exp.In) and node.args.get("field") is not None and dialect != "duckdb":
        # In SQLite and ClickHouse, `x IN name` reads the table with that name.
        raise _fail("After IN, write the values in brackets or a SELECT.")


_LONGEST, _MOST = 1000, 1_000_000                 # letters that a function may make, and rows of a made-up list


def _size(node: exp.Expression) -> None:
    """A read that calculates can still fill the memory: repeat('x', 1000000000) is one short query."""
    made = {exp.Repeat: "times", exp.Pad: "expression", exp.Space: "this"}.get(type(node))
    if made:
        wanted = node.args.get(made)
        if not isinstance(wanted, exp.Literal) or wanted.is_string or not wanted.is_int or int(wanted.name) > _LONGEST:
            raise _fail(f"Write the length in {type(node).__name__.lower()} as a number of at most {_LONGEST:,}.")
    listed = isinstance(node, (exp.GenerateSeries, exp.ExplodingGenerateSeries)) or (
        isinstance(node, exp.Anonymous) and str(node.this).lower() in ("range", "generate_series", "numbers", "sequence"))
    if listed and any(isinstance(n, exp.Literal) and not n.is_string and len(n.name.split(".")[0]) > len(str(_MOST)) - 1 and float(n.name) > _MOST
                      for n in node.find_all(exp.Literal)):
        raise _fail(f"A list of numbers can have at most {_MOST:,} rows.")


def _function(node: exp.Expression, allowed: Iterable[str]) -> None:
    name = str(node.this if isinstance(node.this, str) else node.this.name).lower()
    parent = node.parent
    if isinstance(parent, exp.Dot) and parent.expression is node:       # a.b.fn(): the owner has to allow it by its full name
        name = f"{parent.this.sql()}.{name}".lower().replace('"', "").replace("`", "")
    if name not in allowed:
        raise _fail(f"The function {name} isn't on the list of functions that only calculate.")


class _Names:
    """Finds the table that a query means, or refuses to guess."""

    def __init__(self, known: Iterable[str]) -> None:
        self.parts = {name: tuple(_plain(p) for p in _split(name)) for name in known}

    def find(self, wanted: tuple[str, ...]) -> str | None:
        exact = [n for n, parts in self.parts.items() if parts == wanted]
        if exact:
            return exact[0]
        longer = [n for n, parts in self.parts.items() if len(parts) > len(wanted) and parts[-len(wanted):] == wanted]
        if len(longer) == 1:
            return longer[0]
        if len(longer) > 1:
            raise _fail(f"{'.'.join(wanted)} could be {' or '.join(sorted(longer))}. Write the full name.")
        if len(wanted) == 2 and wanted[-2] in _DEFAULT_SCHEMAS:
            return next((n for n, parts in self.parts.items() if parts == wanted[-1:]), None)
        return None


def _split(name: str) -> list[str]:
    parts, part, quote = [], "", ""
    for char in name:
        if quote:
            quote = "" if char == quote else quote
            part += char
        elif char in "\"`[":
            quote = "]" if char == "[" else char
            part += char
        elif char == ".":
            parts.append(part)
            part = ""
        else:
            part += char
    return [*parts, part]


def _plain(part: str) -> str:
    return part.strip().strip('"`[]').lower()


def plain(name: str) -> str:
    """A table's name without quotes and in small letters, part by part, to compare it with what people write in the settings."""
    return ".".join(_plain(p) for p in _split(name))


def _table(table: exp.Table, names: _Names, allowed: Iterable[str]) -> str | exp.CTE | None:
    """The known table behind this node, the WITH part it means, or None for a function such as generate_series."""
    odd = sorted(k for k, v in table.args.items() if v and k not in _OF_TABLE)
    if odd:
        raise _fail(f"Read the table without {odd[0].replace('_', ' ')}.")
    if isinstance(table.this, exp.Func):
        return None                                                     # its own part has been checked already
    if not isinstance(table.this, (exp.Identifier, exp.Dot)):
        raise _fail("Read from tables by their name only.")
    parts = tuple(_plain(p.name if isinstance(p, exp.Identifier) else p.sql()) for p in table.parts)
    if len(parts) == 1:
        made = _cte(table, table.this)
        if made is not None:
            return made
    found = names.find(parts)
    if not found:
        raise _fail(f"There is no table called {'.'.join(parts)} here. Look at the list of tables first.")
    return found


def _cte(table: exp.Expression, name: exp.Expression) -> exp.CTE | None:
    """The part of a WITH that this place can see under this name. A hidden table must not pass as a part from elsewhere."""
    child: exp.Expression = table
    node = table.parent
    while node is not None:
        holder = node.args.get("with_") or node.args.get("with")
        seen: list[exp.CTE] = []
        if isinstance(holder, exp.With) and child is not holder:
            seen = list(holder.expressions)
        elif isinstance(node, exp.With):
            for cte in node.expressions:
                if cte is child:
                    if node.args.get("recursive"):
                        seen.append(cte)
                    break
                seen.append(cte)
        # `WITH 1 AS x` in ClickHouse names a value, and FROM x would still read a table.
        seen = [c for c in seen if not c.args.get("scalar") and isinstance(c.this, exp.Query)]
        same = [c for c in seen if c.alias == name.name] or [c for c in seen if _plain(c.alias) == _plain(name.name)]
        if same:
            return same[-1]
        child, node = node, node.parent
    return None


def _own_names(tree: exp.Expression, made: list[tuple[exp.Table, exp.CTE]], taken: set[str], dialect: str) -> None:
    """Make sure that the name of a WITH part can only mean that part, also if this parser and the database look for it differently."""
    last = {_plain(_split(t)[-1]) for t in taken}
    used = {_plain(c.alias) for c in tree.find_all(exp.CTE)}
    fresh: dict[int, exp.Identifier] = {}
    for cte in tree.find_all(exp.CTE):
        alias = cte.args.get("alias")
        if not isinstance(alias, exp.TableAlias) or not isinstance(alias.this, exp.Identifier):
            continue
        name = _plain(cte.alias)
        if not cte.args.get("scalar") and (name in last or _SYSTEM.match(name)):
            new = re.sub(r"\W", "_", name) + "_part"
            while new in last or new in used:
                new += "_"
            used.add(new)
            alias.set("this", exp.to_identifier(new))
        fresh[id(cte)] = alias.this
    for table, cte in made:
        old, new = table.this, fresh.get(id(cte))
        if new is None:
            raise _fail("Give every part of WITH a name.")
        table.set("this", new.copy())
        _keep_name(table, old, dialect)


def _keep_name(table: exp.Table, old: exp.Expression, dialect: str) -> None:
    """The columns are written with the name that the query used, so that one stays as an alias."""
    alias = table.args.get("alias")
    if alias is not None and alias.args.get("this"):
        return
    if old.sql(dialect or None) != table.this.sql(dialect or None):
        table.set("alias", exp.TableAlias(this=exp.to_identifier(old.name, quoted=bool(old.args.get("quoted"))),
                                          columns=alias.args.get("columns") if alias is not None else None))


def _short_columns(tree: exp.Expression, real: list[tuple[exp.Table, str]], names: _Names) -> None:
    """`crm.notes.id` becomes `notes.id`, because the table may get an alias. With two tables called notes that would be unclear."""
    used = [_plain(t.name) for t, _ in real if not t.alias]
    for column in list(tree.find_all(exp.Column)):
        if not column.args.get("db"):
            continue
        owner = _plain(column.table)
        if used.count(owner) > 1:
            raise _fail(f"Two tables are called {owner}. Give each a short name of its own.")
        if owner in used and names.find((_plain(column.db), owner)):
            column.set("db", None)
            column.set("catalog", None)


def _point(table: exp.Table, name: str, known: Known, dialect: str) -> None:
    """Point a table at its exact name. With hidden columns, a subquery with the open ones takes its place."""
    exact, old = exp.to_table(name, dialect=dialect or None), table.this
    for one in ("this", "db", "catalog"):
        table.set(one, exact.args.get(one))
    if known.columns is None:
        _keep_name(table, old, dialect)
        return
    if not known.columns:
        raise _fail(f"There is no table called {plain(name)} here. Look at the list of tables first.")
    alias = table.args.get("alias") or exp.TableAlias()
    if not alias.args.get("this"):
        alias.set("this", exp.to_identifier(old.name, quoted=bool(old.args.get("quoted"))))
    beside = {one: table.args.get(one) for one in _BESIDE if table.args.get(one)}
    for one in ("alias", *_BESIDE):
        table.set(one, None)
    whole = table.parent if isinstance(table.parent, exp.Final) else table
    inner = exp.Select(expressions=[exp.column(exp.to_identifier(c, quoted=True)) for c in known.columns])
    outer = exp.Subquery(alias=alias, **beside)
    whole.replace(outer)
    inner.set("from_", exp.From(this=whole))
    outer.set("this", inner)


def _say_hidden(tree: exp.Expression, real: list[tuple[exp.Table, str]], tables: Mapping[str, Known], strict: bool) -> None:
    """A clear message for the plain cases. The others find no such column in the subquery, so the database says it."""
    covered = {name: {_plain(c) for c in tables[name].hidden} for _, name in real if tables[name].columns is not None}
    if not covered:
        return
    owners = {_plain(t.alias_or_name): name for t, name in real if name in covered}
    if strict:
        others = {_plain(t.alias_or_name) for t, name in real if name not in covered} - set(owners)
        every = set().union(*covered.values())
        for node in tree.find_all(exp.Column, exp.Dot, exp.Identifier):
            if _plain(node.name) in every and not (isinstance(node.parent, exp.Column) and _plain(node.parent.table) in others) \
                    and not (isinstance(node, exp.Column) and _plain(node.table) in others):
                raise _fail("This uses a column that this person may not see.")
    alone = len(real) == 1 and tree.find(exp.CTE, exp.Subquery, exp.Lateral) is None
    for column in tree.find_all(exp.Column):
        name = owners.get(_plain(column.table)) if column.table else next(iter(covered)) if alone else None
        if name and _plain(column.name) in covered[name]:
            raise _fail(f"There is no column {_plain(column.name)} in {plain(name)} that this person may see.")
