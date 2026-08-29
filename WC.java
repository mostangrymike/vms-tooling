import java.io.BufferedReader;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

public class WC {
    private static class Counts {
        long lines;
        long words;
        long bytes;

        void add(Counts other) {
            lines += other.lines;
            words += other.words;
            bytes += other.bytes;
        }
    }

    private static Counts count(InputStream input) throws IOException {
        Counts counts = new Counts();
        BufferedReader reader = new BufferedReader(
                new InputStreamReader(input, StandardCharsets.US_ASCII));
        String line;

        while ((line = reader.readLine()) != null) {
            boolean inWord = false;
            counts.lines++;
            counts.bytes += line.length() + 1; // RMS record data plus logical LF
            for (int i = 0; i < line.length(); i++) {
                if (Character.isWhitespace(line.charAt(i))) {
                    inWord = false;
                } else if (!inWord) {
                    counts.words++;
                    inWord = true;
                }
            }
        }
        return counts;
    }

    private static void printCounts(Counts counts, boolean lines, boolean words,
                                    boolean bytes, String name) {
        StringBuilder output = new StringBuilder();
        if (lines) {
            output.append(counts.lines).append(' ');
        }
        if (words) {
            output.append(counts.words).append(' ');
        }
        if (bytes) {
            output.append(counts.bytes).append(' ');
        }
        if (name != null) {
            output.append(name);
        } else if (output.length() > 0) {
            output.setLength(output.length() - 1);
        }
        System.out.println(output.toString());
    }

    public static void main(String[] args) {
        boolean showLines = false;
        boolean showWords = false;
        boolean showBytes = false;
        List<String> files = new ArrayList<String>();
        boolean options = true;
        boolean error = false;

        for (String arg : args) {
            if (options && arg.equals("--")) {
                options = false;
            } else if (options && arg.startsWith("-") && arg.length() > 1) {
                for (int i = 1; i < arg.length(); i++) {
                    char option = arg.charAt(i);
                    if (option == 'l') {
                        showLines = true;
                    } else if (option == 'w') {
                        showWords = true;
                    } else if (option == 'c') {
                        showBytes = true;
                    } else {
                        System.err.println("WC: invalid option -- " + option);
                        System.exit(1);
                    }
                }
            } else {
                options = false;
                files.add(arg);
            }
        }

        if (!showLines && !showWords && !showBytes) {
            showLines = true;
            showWords = true;
            showBytes = true;
        }

        if (files.isEmpty()) {
            try {
                printCounts(count(System.in), showLines, showWords, showBytes, null);
            } catch (IOException e) {
                System.err.println("WC: standard input: " + e.getMessage());
                error = true;
            }
        } else {
            Counts total = new Counts();
            int countedFiles = 0;
            for (String file : files) {
                try {
                    InputStream input = new FileInputStream(file);
                    Counts counts;
                    try {
                        counts = count(input);
                    } finally {
                        input.close();
                    }
                    printCounts(counts, showLines, showWords, showBytes, file);
                    total.add(counts);
                    countedFiles++;
                } catch (IOException e) {
                    System.err.println("WC: " + file + ": " + e.getMessage());
                    error = true;
                }
            }
            if (files.size() > 1 && countedFiles > 0) {
                printCounts(total, showLines, showWords, showBytes, "total");
            }
        }

        if (error) {
            System.exit(1);
        }
    }
}
