# PDF to Bangla Translator

A Python script that converts PDF files to Bangla while preserving layout, formatting, tables, and images as much as possible.

## Features

- **Layout Preservation**: Uses `pdf2docx` to convert PDF → DOCX, maintaining tables, margins, and images
- **Bangla Translation**: Uses Google Translate via `deep-translator` for accurate Bangla translation
- **PDF Regeneration**: Converts translated DOCX back to PDF using LibreOffice (when available)
- **Dependencies**: Minimal, easy-to-install Python packages

## Prerequisites

- Python 3.7+
- Internet connection (for translation service)

## Installation

1. **Clone or copy this project folder**

2. **Install dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

3. **Optional: Install LibreOffice** (for better PDF quality)
   - Download from: https://www.libreoffice.org/download/
   - Required for optimal DOCX → PDF conversion with layout preservation

## Usage

Run the script:

```bash
python pdf_translator.py
```

### Interactive Mode

The script will prompt you interactively:

1. **Enter PDF file path**: Provide the path to your input PDF file
   - Example: `C:\docs\mydocument.pdf` or `/home/user/docs/mydocument.pdf`

2. **Output files generated**:
   - `mydocument_bangla.pdf` - The translated Bangla PDF
   - `mydocument_intermediate.docx` - Intermediate file (automatically cleaned up)

### Non-Interactive Mode (Command Line)

You can also run with arguments:

```bash
python pdf_translator.py --input "C:\docs\mydocument.pdf" --output "C\output\bangla.pdf"
```

## How It Works

1. **PDF → DOCX**: Uses `pdf2docx` library to convert PDF while preserving tables, formatting, and layout
2. **Text Translation**: Reads all text from the DOCX file and translates it to Bangla using Google Translate
3. **DOCX → PDF**: Converts the translated DOCX back to PDF using LibreOffice (preferred) or a basic fallback method

## Output Quality

- **Best results**: When the original PDF has clear text, standard fonts, and minimal complex formatting
- **Challenging cases**: PDFs with columns, special graphics, handwritten text, or unusual layouts may have reduced quality
- **Translation accuracy**: Google Translate provides good general translation but may need review for technical or nuanced content

## Customization

- **Change target language**: Modify `target_language='bn'` in the script to translate to a different language
- **Adjust translation service**: Modify the `translate_docx_text` function to use a different translator
- **Layout optimization**: For specific PDF types, you may need to pre-process the PDF before conversion

## Notes

- The script creates an intermediate DOCX file that is automatically cleaned up after completion
- Translation requires an internet connection
- For sensitive or confidential documents, consider using offline translation tools
- Complex PDFs may require manual review and adjustment of the output

## License

This project is open source and available for modification.

## Troubleshooting

- **`libreoffice not found`**: The script will use a basic fallback method (quality may be lower)
- **Import errors**: Run `pip install -r requirements.txt` to ensure all dependencies are installed
- **Translation failures**: Check your internet connection or try running again