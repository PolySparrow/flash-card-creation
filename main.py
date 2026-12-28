import csv
import email
import glob
import hashlib
import re
from pathlib import Path
from typing import Dict, List, Set


MAX_ANSWERS = 12
DEFAULT_OUTPUT_CSV = "anthropic_ccar_f.csv"
DEFAULT_OUTPUT_SUMMARY = "anthropic_ccar_f_summary.txt"


# ---------------------------------------------------------------------------
# General text utilities
# ---------------------------------------------------------------------------


def clean_text(text: str) -> str:
    """Normalize whitespace while preserving readable punctuation."""
    return re.sub(r"\s+", " ", text).strip()


def normalize_text(text: str) -> str:
    """Create a stable hash used for duplicate detection."""
    normalized = clean_text(text).lower()
    normalized = re.sub(r"[^\w\s]", "", normalized)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def natural_sort_key(filepath: str):
    """Sort filenames naturally, e.g. PAGE_2 before PAGE_10."""
    name = Path(filepath).name.lower()
    return [
        int(part) if part.isdigit() else part
        for part in re.split(r"(\d+)", name)
    ]


def exam_tags(source_file: str, html_content: str) -> str:
    """Return useful tags based on the page content and filename."""
    lower_content = html_content.lower()
    lower_file = source_file.lower()

    tags = ["examtopics"]

    if "anthropic" in lower_content or "ccar-f" in lower_content:
        tags.extend(["anthropic", "ccar-f"])
    elif "snowpro" in lower_content or "snowflake" in lower_content:
        tags.extend(["snowflake", "snowpro"])
    else:
        tags.append("exam")

    if "page_" in lower_file:
        tags.append("multi-page")

    return " ".join(tags)


# ---------------------------------------------------------------------------
# File reading
# ---------------------------------------------------------------------------


def read_html_file(filepath: str) -> str:
    """
    Read HTML or MHTML files and return the HTML document as text.
    """
    with open(filepath, "rb") as file:
        raw = file.read()

    is_mhtml = raw[:5] == b"From " or b"MIME-Version:" in raw[:500]

    if is_mhtml:
        message = email.message_from_bytes(raw)

        for part in message.walk():
            if part.get_content_type() != "text/html":
                continue

            payload = part.get_payload(decode=True)

            if payload is None:
                continue

            charset = part.get_content_charset() or "utf-8"

            try:
                return payload.decode(charset, errors="replace")
            except LookupError:
                return payload.decode("utf-8", errors="replace")

        return raw.decode("utf-8", errors="replace")

    return raw.decode("utf-8", errors="replace")


def detect_source(html_content: str) -> str:
    """Identify the supported page format."""
    if "result-pane--question-result-pane--" in html_content:
        return "udemy"

    if "exam-question-card" in html_content:
        return "examtopics"

    return "unknown"


# ---------------------------------------------------------------------------
# ExamTopics parser
# ---------------------------------------------------------------------------


def extract_question_text(card) -> str:
    """Extract and clean the question text from an ExamTopics card."""
    question_element = card.find("p", class_="card-text")

    if not question_element:
        choices_container = card.find(
            "div",
            class_="question-choices-container",
        )

        if choices_container:
            question_element = choices_container.find_previous_sibling(
                ["p", "div"]
            )

    if not question_element:
        question_element = card.find("p")

    if not question_element:
        return ""

    text = question_element.get_text(separator=" ", strip=True)
    text = clean_text(text)

    text = re.sub(
        r"^Question\s*#?\d+:?\s*",
        "",
        text,
        flags=re.IGNORECASE,
    )

    text = re.sub(
        r"^Topic\s+\d+:?\s*",
        "",
        text,
        flags=re.IGNORECASE,
    )

    return clean_text(text)


def extract_examtopics_answers(card) -> Dict[str, List[str]]:
    """Extract all answers and marked correct answers."""
    all_answers: List[str] = []
    correct_answers: List[str] = []

    choices_container = card.find(
        "div",
        class_="question-choices-container",
    )

    if not choices_container:
        return {
            "all_answers": [],
            "correct_answers": [],
        }

    choice_items = choices_container.find_all(
        "li",
        class_="multi-choice-item",
    )

    for item in choice_items:
        answer_copy = item

        letter_span = answer_copy.find(
            "span",
            class_="multi-choice-letter",
        )

        if letter_span:
            letter_span.decompose()

        for badge in answer_copy.find_all("span", class_="badge"):
            badge.decompose()

        answer_text = answer_copy.get_text(
            separator=" ",
            strip=True,
        )
        answer_text = clean_text(answer_text)

        if len(answer_text) < 2:
            continue

        all_answers.append(answer_text)

        item_classes = item.get("class", [])

        if (
            "correct-choice" in item_classes
            or "correct-hidden" in item_classes
        ):
            correct_answers.append(answer_text)

    return {
        "all_answers": all_answers,
        "correct_answers": correct_answers,
    }


def scrape_examtopics_page(
    html_content: str,
    source_file: str = "",
) -> List[Dict]:
    """Extract questions from an ExamTopics HTML page."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html_content, "html.parser")
    questions: List[Dict] = []

    question_cards = soup.find_all(
        "div",
        class_="card exam-question-card",
    )

    print(
        f"  Found {len(question_cards)} question cards "
        f"in {source_file}"
    )

    tags = exam_tags(source_file, html_content)

    for index, card in enumerate(question_cards, 1):
        try:
            question_text = extract_question_text(card)

            if not question_text or len(question_text) < 10:
                print(
                    f"    Question {index}: "
                    "question text missing or too short"
                )
                continue

            answer_data = extract_examtopics_answers(card)

            all_answers = answer_data["all_answers"]
            correct_answers = answer_data["correct_answers"]

            if not all_answers:
                print(
                    f"    Question {index}: no answers found, skipping"
                )
                continue

            if not correct_answers:
                print(
                    f"    Question {index}: no marked correct answer; "
                    "defaulting to first answer"
                )
                correct_answers = [all_answers[0]]

            questions.append(
                {
                    "question": question_text,
                    "all_answers": all_answers,
                    "correct_answers": correct_answers,
                    "is_multiple": len(correct_answers) > 1,
                    "answer_explanations": {},
                    "explanation": "",
                    "tags": tags,
                    "source_file": source_file,
                }
            )

        except Exception as error:
            print(
                f"    Question {index}: extraction error: {error}"
            )

    return questions


# ---------------------------------------------------------------------------
# Udemy parser
# ---------------------------------------------------------------------------


def scrape_udemy_page(
    html_content: str,
    source_file: str = "",
) -> List[Dict]:
    """Extract questions from a Udemy practice-test results page."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html_content, "html.parser")
    questions: List[Dict] = []

    question_blocks = soup.find_all(
        "div",
        class_=lambda value: (
            value
            and "result-pane--question-result-pane--" in value
        ),
    )

    print(
        f"  Found {len(question_blocks)} question blocks "
        f"in {source_file}"
    )

    for index, block in enumerate(question_blocks, 1):
        try:
            prompt = block.find(id="question-prompt")

            if not prompt:
                print(
                    f"    Question {index}: "
                    "no question prompt found"
                )
                continue

            question_text = prompt.get_text(
                separator=" ",
                strip=True,
            )
            question_text = clean_text(question_text)

            if len(question_text) < 10:
                continue

            all_answers: List[str] = []
            correct_answers: List[str] = []
            answer_explanations: Dict[str, str] = {}

            answer_panes = block.find_all(
                "div",
                class_=lambda value: (
                    value
                    and "result-pane--answer-result-pane--" in value
                ),
            )

            for pane in answer_panes:
                answer_element = pane.find(id="answer-text")

                if not answer_element:
                    continue

                answer_text = answer_element.get_text(
                    separator=" ",
                    strip=True,
                )
                answer_text = clean_text(answer_text)

                if len(answer_text) < 2:
                    continue

                all_answers.append(answer_text)

                correct_wrapper = pane.find(
                    "div",
                    class_=lambda value: (
                        value
                        and "answer-result-pane--answer-correct--"
                        in value
                    ),
                )

                if correct_wrapper:
                    correct_answers.append(answer_text)

                explanation_element = pane.find(
                    id="question-explanation",
                )

                if explanation_element:
                    explanation_text = explanation_element.get_text(
                        separator=" ",
                        strip=True,
                    )
                    explanation_text = clean_text(explanation_text)

                    if explanation_text:
                        answer_explanations[answer_text] = (
                            explanation_text
                        )

            if not all_answers:
                print(
                    f"    Question {index}: "
                    "no answers found, skipping"
                )
                continue

            if not correct_answers:
                print(
                    f"    Question {index}: no correct answer found; "
                    "defaulting to first answer"
                )
                correct_answers = [all_answers[0]]

            overall_explanation = ""
            overall_element = block.find(id="overall-explanation")

            if overall_element:
                overall_explanation = overall_element.get_text(
                    separator=" ",
                    strip=True,
                )
                overall_explanation = clean_text(
                    overall_explanation
                )

            explanation = ""

            if overall_explanation:
                explanation = f"OVERALL: {overall_explanation}"

            questions.append(
                {
                    "question": question_text,
                    "all_answers": all_answers,
                    "correct_answers": correct_answers,
                    "is_multiple": len(correct_answers) > 1,
                    "answer_explanations": answer_explanations,
                    "explanation": explanation,
                    "tags": "udemy",
                    "source_file": source_file,
                }
            )

        except Exception as error:
            print(
                f"    Question {index}: extraction error: {error}"
            )

    return questions


# ---------------------------------------------------------------------------
# Question processing
# ---------------------------------------------------------------------------


def scrape_from_files(html_files: List[str]) -> List[Dict]:
    """Read, parse, and deduplicate questions from all input files."""
    all_questions: List[Dict] = []
    seen_questions: Set[str] = set()

    print("\n" + "=" * 70)
    print(f"Processing {len(html_files)} input file(s)")
    print("=" * 70)

    for html_file in sorted(html_files, key=natural_sort_key):
        print(f"\nProcessing: {html_file}")

        try:
            html_content = read_html_file(html_file)
            source = detect_source(html_content)

            print(f"  Detected format: {source}")

            if source == "udemy":
                questions = scrape_udemy_page(
                    html_content,
                    Path(html_file).name,
                )
            elif source == "examtopics":
                questions = scrape_examtopics_page(
                    html_content,
                    Path(html_file).name,
                )
            else:
                print(
                    "  Unsupported or unrecognized HTML format; "
                    "skipping"
                )
                continue

            unique_questions: List[Dict] = []
            duplicate_count = 0

            for question in questions:
                key = normalize_text(question["question"])

                if key in seen_questions:
                    duplicate_count += 1
                    continue

                seen_questions.add(key)
                unique_questions.append(question)

            if duplicate_count:
                print(
                    f"  Removed {duplicate_count} duplicate question(s)"
                )

            all_questions.extend(unique_questions)

            print(
                f"  Added {len(unique_questions)} unique question(s)"
            )

        except Exception as error:
            print(f"  Error processing {html_file}: {error}")

    return all_questions


def reorder_answers_for_anki(
    all_answers: List[str],
    correct_answers: List[str],
) -> List[str]:
    """
    Keep all correct answers and fill remaining slots with wrong answers.
    """
    if len(all_answers) <= MAX_ANSWERS:
        return all_answers

    correct = [
        answer for answer in all_answers
        if answer in correct_answers
    ]

    incorrect = [
        answer for answer in all_answers
        if answer not in correct_answers
    ]

    remaining_slots = MAX_ANSWERS - len(correct)

    if remaining_slots < 0:
        print(
            "  Warning: more correct answers than available Anki slots; "
            f"truncating to {MAX_ANSWERS}"
        )
        return correct[:MAX_ANSWERS]

    return correct + incorrect[:remaining_slots]


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def validate_questions(questions: List[Dict]) -> None:
    """Print warnings for malformed or suspicious extracted questions."""
    print("\n" + "=" * 70)
    print("VALIDATION")
    print("=" * 70)

    warning_count = 0

    for index, question in enumerate(questions, 1):
        question_text = question.get("question", "")
        all_answers = question.get("all_answers", [])
        correct_answers = question.get("correct_answers", [])

        if len(question_text) < 10:
            print(
                f"  Warning: question {index} has very little text"
            )
            warning_count += 1

        if not all_answers:
            print(
                f"  Warning: question {index} has no answers"
            )
            warning_count += 1

        if not correct_answers:
            print(
                f"  Warning: question {index} has no correct answers"
            )
            warning_count += 1

        missing_answers = [
            answer for answer in correct_answers
            if answer not in all_answers
        ]

        if missing_answers:
            print(
                f"  Warning: question {index} has correct answers "
                f"missing from its answer list: {missing_answers}"
            )
            warning_count += 1

        if len(all_answers) > MAX_ANSWERS:
            print(
                f"  Note: question {index} has "
                f"{len(all_answers)} answers; it will be reduced to "
                f"{MAX_ANSWERS}"
            )

    if warning_count == 0:
        print("  No validation warnings found.")

    print(f"  Total questions: {len(questions)}")


# ---------------------------------------------------------------------------
# Anki CSV export
# ---------------------------------------------------------------------------


def create_anki_csv(
    questions: List[Dict],
    output_file: str = DEFAULT_OUTPUT_CSV,
) -> None:
    """Write extracted questions in the expected Anki CSV format."""
    answer_fields = [
        f"Q_{index}"
        for index in range(1, MAX_ANSWERS + 1)
    ]

    explanation_fields = [
        f"E_{index}"
        for index in range(1, MAX_ANSWERS + 1)
    ]

    with open(
        output_file,
        "w",
        encoding="utf-8",
        newline="",
    ) as file:
        writer = csv.writer(file)

        writer.writerow(
            [
                "Question",
                "QType",
                "Answers",
                *answer_fields,
                *explanation_fields,
                "Explanation",
                "Tags",
            ]
        )

        single_count = 0
        multiple_count = 0
        truncated_count = 0

        for question_data in questions:
            question_text = question_data["question"]
            all_answers = list(question_data["all_answers"])
            correct_answers = question_data["correct_answers"]
            answer_explanations = question_data.get(
                "answer_explanations",
                {},
            )
            explanation = question_data.get("explanation", "")
            tags = question_data.get("tags", "")

            if len(all_answers) > MAX_ANSWERS:
                all_answers = reorder_answers_for_anki(
                    all_answers,
                    correct_answers,
                )
                truncated_count += 1

            is_multiple = len(correct_answers) > 1

            if is_multiple:
                question_text = (
                    f"[SELECT {len(correct_answers)}] "
                    f"{question_text}"
                )
                tags = f"{tags} multiple-answer"
                multiple_count += 1
            else:
                single_count += 1

            answer_flags = [
                "1" if answer in correct_answers else "0"
                for answer in all_answers[:MAX_ANSWERS]
            ]

            answer_string = " ".join(answer_flags)

            answer_cells = [
                all_answers[index]
                if index < len(all_answers)
                else ""
                for index in range(MAX_ANSWERS)
            ]

            explanation_cells = [
                answer_explanations.get(
                    all_answers[index],
                    "",
                )
                if index < len(all_answers)
                else ""
                for index in range(MAX_ANSWERS)
            ]

            row = [
                question_text,
                "1" if is_multiple else "2",
                answer_string,
                *answer_cells,
                *explanation_cells,
                explanation,
                tags,
            ]

            writer.writerow(row)

    print("\n" + "=" * 70)
    print(f"Created {len(questions)} Anki cards")
    print(f"Output file: {output_file}")
    print(f"Single-answer questions: {single_count}")
    print(f"Multiple-answer questions: {multiple_count}")
    print(f"Questions truncated to {MAX_ANSWERS} answers: "
          f"{truncated_count}")
    print("=" * 70)


# ---------------------------------------------------------------------------
# Preview and summary export
# ---------------------------------------------------------------------------


def preview_questions(
    questions: List[Dict],
    count: int = 3,
) -> None:
    """Print a short preview of extracted questions."""
    print("\n" + "=" * 70)
    print("PREVIEW")
    print("=" * 70)

    for index, question in enumerate(questions[:count], 1):
        question_type = (
            "MULTIPLE CHOICE"
            if question["is_multiple"]
            else "SINGLE CHOICE"
        )

        print(f"\n--- Question {index} ---")
        print(f"Source: {question.get('source_file', 'Unknown')}")
        print(f"Type: {question_type}")
        print(f"Q: {question['question']}")

        print(
            f"\nAnswers ({len(question['all_answers'])} total):"
        )

        answer_explanations = question.get(
            "answer_explanations",
            {},
        )

        for answer_index, answer in enumerate(
            question["all_answers"],
            1,
        ):
            marker = (
                "CORRECT"
                if answer in question["correct_answers"]
                else "       "
            )

            print(
                f"  {marker} "
                f"{answer_index}. {answer}"
            )

            answer_explanation = answer_explanations.get(
                answer,
                "",
            )

            if answer_explanation:
                print(
                    f"           Explanation: "
                    f"{answer_explanation}"
                )

        print(
            f"\nCorrect answers: "
            f"{len(question['correct_answers'])}"
        )

        if question.get("explanation"):
            print(
                f"Overall explanation: "
                f"{question['explanation']}"
            )


def export_summary(
    questions: List[Dict],
    output_file: str = DEFAULT_OUTPUT_SUMMARY,
) -> None:
    """Export a human-readable review file."""
    with open(
        output_file,
        "w",
        encoding="utf-8",
    ) as file:
        file.write(f"Total Questions: {len(questions)}\n")
        file.write("=" * 80 + "\n\n")

        for index, question in enumerate(questions, 1):
            question_type = (
                "MULTIPLE"
                if question["is_multiple"]
                else "SINGLE"
            )

            file.write(
                f"Question {index} "
                f"(from {question.get('source_file', 'Unknown')}):\n"
            )
            file.write(f"Type: {question_type}\n")
            file.write(f"{question['question']}\n\n")

            answer_explanations = question.get(
                "answer_explanations",
                {},
            )

            for answer_index, answer in enumerate(
                question["all_answers"],
                1,
            ):
                marker = (
                    "[+]"
                    if answer in question["correct_answers"]
                    else "[ ]"
                )

                file.write(
                    f"  {marker} {answer_index}. {answer}\n"
                )

                answer_explanation = answer_explanations.get(
                    answer,
                    "",
                )

                if answer_explanation:
                    file.write(
                        f"       Explanation: "
                        f"{answer_explanation}\n"
                    )

            if question.get("explanation"):
                file.write(
                    f"\nOverall explanation:\n"
                    f"{question['explanation']}\n"
                )

            file.write("\n" + "-" * 80 + "\n\n")

    print(f"Summary exported to {output_file}")


# ---------------------------------------------------------------------------
# Input file discovery
# ---------------------------------------------------------------------------


def find_html_files() -> List[str]:
    """Find HTML and MHTML files in the current directory."""
    files = glob.glob("*.html") + glob.glob("*.htm")
    files += glob.glob("*.mhtml") + glob.glob("*.mht")

    files = sorted(set(files), key=natural_sort_key)

    print(f"Found {len(files)} supported input file(s):")

    for filepath in files:
        print(f"  - {filepath}")

    return files


# ---------------------------------------------------------------------------
# Main program
# ---------------------------------------------------------------------------


def main() -> None:
    print("=" * 70)
    print("ExamTopics / Udemy to Anki Converter")
    print("=" * 70)

    html_files = find_html_files()

    if not html_files:
        print("\nNo HTML or MHTML files found.")
        print("\nPlace your saved files in the same directory as this script.")
        print("Supported extensions: .html, .htm, .mhtml, .mht")
        return

    questions = scrape_from_files(html_files)

    if not questions:
        print("\nNo questions were extracted.")
        print("\nTroubleshooting:")
        print(
            "  - ExamTopics: save the page after revealing answers"
        )
        print(
            "  - Udemy: save the completed practice-test results page"
        )
        print(
            "  - Confirm that the file contains question cards"
        )
        return

    validate_questions(questions)
    preview_questions(questions, count=3)

    create_anki_csv(
        questions,
        DEFAULT_OUTPUT_CSV,
    )

    export_summary(
        questions,
        DEFAULT_OUTPUT_SUMMARY,
    )

    print("\nNext steps:")
    print(f"  1. Review {DEFAULT_OUTPUT_SUMMARY}")
    print(f"  2. Import {DEFAULT_OUTPUT_CSV} into Anki")
    print("  3. Select comma as the field separator")
    print("  4. Map the fields to your AllInOne note type")
    print(
        "  5. Use QType 1 for multiple-answer and "
        "QType 2 for single-answer questions"
    )


if __name__ == "__main__":
    main()