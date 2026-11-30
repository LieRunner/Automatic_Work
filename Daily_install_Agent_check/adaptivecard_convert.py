import pyperclip

SECTIONS = {
    "설치 현황",
    "온라인 현황",
    "오프라인 현황",
}


lines = [
    x.strip()
    for x in pyperclip.paste().splitlines()
    if x.strip()
]

out = []

i = 0

while i < len(lines):

    if lines[i] in SECTIONS:

        section = lines[i]

        out.append(section)
        out.append("구분\t개수\tWindows\tLinux")

        i += 5

        while i < len(lines):

            if lines[i] in SECTIONS:
                break

            if i + 3 >= len(lines):
                break

            out.append(
                f"{lines[i]}\t{lines[i+1]}\t{lines[i+2]}\t{lines[i+3]}"
            )

            i += 4

        out.append("")
        continue

    i += 1

result = "\n".join(out)

pyperclip.copy(result)

print("변환 완료")
print("결과가 클립보드에 복사되었습니다.")
