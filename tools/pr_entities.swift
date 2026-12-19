// Optional macOS name detector for tools/pr_guard.py. Local English model.
// Read a JSON array from stdin and return one Boolean per document. No names,
// excerpts, files or user configuration cross the output boundary.
import Foundation
import NaturalLanguage

func containsName(_ text: String, using tagger: NLTagger) -> Bool {
    guard !text.isEmpty else { return false }
    tagger.string = text
    let range = text.startIndex..<text.endIndex
    tagger.setLanguage(.english, range: range)
    var found = false
    tagger.enumerateTags(
        in: range, unit: .word, scheme: .nameType,
        options: [.omitWhitespace, .omitPunctuation, .joinNames]
    ) { tag, _ in
        found = tag == NLTag.personalName
        return !found
    }
    return found
}

do {
    let payload = FileHandle.standardInput.readDataToEndOfFile()
    let documents = try JSONDecoder().decode([String].self, from: payload)
    let tagger = NLTagger(tagSchemes: [.nameType])
    let results = documents.map { text in
        autoreleasepool { containsName(text, using: tagger) }
    }
    FileHandle.standardOutput.write(try JSONEncoder().encode(results))
} catch {
    exit(2)
}
