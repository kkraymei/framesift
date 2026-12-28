#!/bin/zsh
# 用 macOS 系统自带的苹果编码器把图片批量转换为 HEIC，无需安装任何软件。
#
# 这是 Finder 右键操作“转换为 HEIC”的源码，改动后运行 python3 mac/build.py 重新生成。
# 也可直接在终端使用：zsh mac/to-heic.sh <文件或文件夹...>
#
# 环境变量：
#   TO_HEIC_QUALITY  质量 1-100，默认 80。这是苹果编码器的标度，80 与访达
#                    “转换图像”是同一档。
#   TO_HEIC_NO_UI=1  不弹出通知和对话框

export LANG=en_US.UTF-8
quality=${TO_HEIC_QUALITY:-80}
if [[ "$quality" != <1-100> ]]; then
  print -u2 "质量必须是 1-100 的整数: $quality"
  exit 2
fi

work=$(/usr/bin/mktemp -d "${TMPDIR:-/tmp}/to-heic.XXXXXX") || exit 1
trap '/bin/rm -rf "$work"' EXIT
trap 'exit 130' INT TERM

# ---- 收集图片：文件夹递归，跳过隐藏项目以及照片图库、App 等包的内部 ----
match=(-iname '*.jpg' -o -iname '*.jpeg' -o -iname '*.jfif' -o -iname '*.png'
       -o -iname '*.tif' -o -iname '*.tiff' -o -iname '*.bmp' -o -iname '*.webp' -o -iname '*.gif')
prune=(-name '.*' -o -iname '*.photoslibrary' -o -iname '*.photolibrary' -o -iname '*.aplibrary'
       -o -iname '*.app' -o -iname '*.lrdata' -o -iname '*.bundle')
for item in "$@"; do
  item=${item:a}  # 设置文件时间的系统接口要求绝对路径
  if [[ -d "$item" ]]; then
    /usr/bin/find "$item" -mindepth 1 \( "${prune[@]}" \) -prune -o -type f \( "${match[@]}" \) -print0
  elif [[ -f "$item" ]]; then
    case "${item:e:l}" in
      jpg|jpeg|jfif|png|tif|tiff|bmp|webp|gif) printf '%s\0' "$item" ;;
    esac
  fi
done > "$work/files"

# ---- 转换：系统 JavaScript 直接调用 ImageIO ----
cat > "$work/convert.js" <<'JS'
ObjC.import('Foundation');
ObjC.import('ImageIO');

// 与 src/frameshift/heic.py 相同的优先级：拍摄时间 > 数字化时间 > 修改时间；无效日期视为没有
function captureDate(props, modified) {
  const exif = props['{Exif}'] || {}, tiff = props['{TIFF}'] || {};
  for (const raw of [exif.DateTimeOriginal, exif.DateTimeDigitized, tiff.DateTime, modified]) {
    const m = /^\s*(\d{4})[:-](\d\d)[:-](\d\d)(?:[ T](\d\d):(\d\d)(?::(\d\d))?)?/.exec(raw || '');
    if (!m) continue;
    const [y, mo, d, h, mi, s] = m.slice(1).map(v => Number(v || 0));
    const date = new Date(y, mo - 1, d, h, mi, s);
    if (y >= 1900 && date.getMonth() === mo - 1 && date.getDate() === d && h < 24 && mi < 60 && s < 60)
      return $.NSDate.dateWithTimeIntervalSince1970(date.getTime() / 1000);
  }
  return null;
}

// ImageIO 会把只剩一半的文件也当作成功解码（缺失部分是灰块），所以先自行检查主图是否完整
function isComplete(path) {
  const data = $.NSData.dataWithContentsOfFileOptionsError(path, 1 /* 内存映射 */, $());
  const size = Number(data.length);
  const read = (at, n) => at + n > size ? '' : ObjC.unwrap($.NSString.alloc.initWithDataEncoding(
    data.subdataWithRange($.NSMakeRange(at, n)), $.NSISOLatin1StringEncoding));
  const num = (str, little) => (little ? [...str].reverse() : [...str])
    .reduce((v, c) => v * 256 + c.charCodeAt(0), 0);
  const has = (base64, from) => from < size && Number(data.rangeOfDataOptionsRange(
    $.NSData.alloc.initWithBase64EncodedStringOptions(base64, 0), 0,
    $.NSMakeRange(from, size - from)).length) > 0;
  const head = read(0, Math.min(size, 32));

  if (head.startsWith('\xff\xd8')) {            // JPEG：跳过各段（含缩略图），正文之后要有结束标记
    let at = 2;
    while (at + 4 <= size) {
      const marker = read(at, 2);
      if (marker[0] !== '\xff') return true;    // 结构不规范，交给系统解码器判断
      if (marker[1] === '\xff') { at++; continue; }
      if (marker[1] === '\xda') return has('/9k=', at);
      at += 2 + num(read(at + 2, 2));
    }
    return false;
  }
  if (head.startsWith('\x89PNG')) return has('SUVORA==', 8);
  if (head.startsWith('RIFF')) return num(head.slice(4, 8), true) + 8 <= size;
  if (head.startsWith('BM') && num(head.slice(14, 18), true) >= 40) {
    const compression = num(read(30, 4), true);
    if (compression !== 0 && compression !== 3) return true;
    const height = num(read(22, 4), true), rows = height > 0x7fffffff ? 2 ** 32 - height : height;
    const stride = Math.ceil(num(read(18, 4), true) * num(read(28, 2), true) / 32) * 4;
    return num(read(10, 4), true) + stride * rows <= size;
  }
  if (head.startsWith('GIF8')) {                // 只会用到第一帧，走到它的数据块结尾即可
    const table = flags => flags & 0x80 ? 3 * 2 ** ((flags & 7) + 1) : 0;
    let at = 13 + table(num(head[10]));
    for (;;) {
      const kind = read(at, 1);
      if (kind !== '!' && kind !== ',') return false;
      at += kind === '!' ? 2 : 11 + table(num(read(at + 9, 1)));
      for (;;) {
        const n = read(at, 1);
        if (!n) return false;
        at += 1 + num(n);
        if (n === '\0') break;
      }
      if (kind === ',') return true;
    }
  }
  if (head.startsWith('II*\0') || head.startsWith('MM\0*')) {  // TIFF：第一页的每块数据都要在文件内
    const le = head[0] === 'I', ifd = num(head.slice(4, 8), le), tags = {};
    const count = read(ifd, 2);
    if (!count) return false;
    for (let i = 0; i < num(count, le); i++) {
      const entry = read(ifd + 2 + i * 12, 12);
      if (!entry) return false;
      const tag = num(entry.slice(0, 2), le), width = { 3: 2, 4: 4 }[num(entry.slice(2, 4), le)];
      if (![273, 279, 324, 325].includes(tag) || !width) continue;
      const n = num(entry.slice(4, 8), le) * width;
      const raw = n <= 4 ? entry.slice(8, 8 + n) : read(num(entry.slice(8, 12), le), n);
      if (!raw) return false;
      tags[tag] = raw.match(new RegExp(`[^]{${width}}`, 'g')).map(v => num(v, le));
    }
    const offsets = tags[273] || tags[324], lengths = tags[279] || tags[325];
    return !offsets || !lengths || offsets.every((o, i) => o + (lengths[i] || 0) <= size);
  }
  return true;
}

function convert(src, quality) {
  const fm = $.NSFileManager.defaultManager;
  const dst = src.replace(/\.[^.\/]+$/, '') + '.HEIC';
  if (fm.fileExistsAtPath(dst)) return 'skip';

  const source = $.CGImageSourceCreateWithURL($.NSURL.fileURLWithPath(src), $());
  // 损坏或伪装成图片的文件在这里拦下
  if ($.CGImageSourceGetCount(source) < 1) return 'fail\t无法读取图片';
  if (!isComplete(src)) return 'fail\t文件不完整';
  const props = ObjC.deepUnwrap(ObjC.castRefToObject(
    $.CGImageSourceCopyPropertiesAtIndex(source, 0, $()))) || {};

  // 先写隐藏的临时文件，成功后再改名：中断时不会留下残缺的 HEIC，也不会覆盖已有文件
  const tmp = src.replace(/[^\/]+$/, '') + '.to-heic-' + ObjC.unwrap($.NSUUID.UUID.UUIDString) + '.tmp';
  try {
    const dest = $.CGImageDestinationCreateWithURL($.NSURL.fileURLWithPath(tmp), $('public.heic'), 1, $());
    $.CGImageDestinationAddImageFromSource(dest, source, 0,
      $({ kCGImageDestinationLossyCompressionQuality: quality / 100 }));
    if (!$.CGImageDestinationFinalize(dest)) return 'fail\t编码失败（文件损坏或文件夹不可写）';

    // 个别文件的“修改时间”不出现在属性里，只能从 XMP 映射中读到
    const modified = ObjC.unwrap(ObjC.castRefToObject($.CGImageMetadataCopyStringValueWithPath(
      $.CGImageSourceCopyMetadataAtIndex(source, 0, $()), $(), $('xmp:ModifyDate'))));
    const date = captureDate(props, modified) ||
      fm.attributesOfItemAtPathError(src, $()).objectForKey('NSFileModificationDate');
    const times = $.NSMutableDictionary.alloc.init;
    times.setObjectForKey(date, $('NSFileCreationDate'));
    times.setObjectForKey(date, $('NSFileModificationDate'));
    fm.setAttributesOfItemAtPathError(times, tmp, $());  // 失败不影响图片本身

    if (!fm.moveItemAtPathToPathError(tmp, dst, $()))
      return fm.fileExistsAtPath(dst) ? 'skip' : 'fail\t无法写入文件夹';
    return 'ok';
  } finally {
    if (fm.fileExistsAtPath(tmp)) fm.removeItemAtPathError(tmp, $());
  }
}

function run(argv) {
  const quality = Number(argv[0]);
  return argv.slice(1).map(src => {
    let result;
    try { result = convert(src, quality); } catch (e) { result = 'fail\t' + e.message; }
    return result + '\t' + src.replace(/[\n\t]/g, ' ');
  }).join('\n');
}
JS

total=$(/usr/bin/tr -dc '\0' < "$work/files" | /usr/bin/wc -c | /usr/bin/tr -d ' ')
if (( total )); then
  # 分批启动，避免几千张图片时参数过长或内存持续增长
  /usr/bin/xargs -0 -n 40 /usr/bin/osascript -l JavaScript "$work/convert.js" "$quality" \
    < "$work/files" > "$work/results" 2> "$work/errors"
  ok=$(/usr/bin/grep -c '^ok' "$work/results")
  skipped=$(/usr/bin/grep -c '^skip' "$work/results")
  failed=$(( total - ok - skipped ))  # 进程意外退出、没有结果的文件也算失败
  summary="成功 $ok，跳过 $skipped（已有同名 HEIC），失败 $failed"
else
  ok=0 skipped=0 failed=0
  summary="没有找到可转换的图片"
fi

# ---- 报告结果 ----
print -r -- "$summary"
details=$(/usr/bin/awk -F'\t' '$1=="fail"{n=split($3,p,"/"); print p[n] " — " $2}' "$work/results" 2>/dev/null)
[[ -n "$details" ]] && print -r -- "$details"
(( failed )) && [[ -s "$work/errors" ]] && /bin/cat "$work/errors" >&2

if [[ -z "$TO_HEIC_NO_UI" ]]; then
  if (( failed )); then
    /usr/bin/osascript - "$summary" "$(print -r -- "$details" | /usr/bin/head -n 10)" >/dev/null 2>&1 <<'AS'
on run {summary, details}
  activate
  display alert "转换为 HEIC：有图片未能转换" message summary & return & return & details as warning giving up after 120
end run
AS
  else
    /usr/bin/osascript - "$summary" >/dev/null 2>&1 <<'AS'
on run {summary}
  display notification summary with title "转换为 HEIC"
end run
AS
  fi
fi
(( failed == 0 && total > 0 ))
