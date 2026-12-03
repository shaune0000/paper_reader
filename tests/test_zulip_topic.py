from zulip_handler import MAX_TOPIC_LENGTH, normalize_topic

from read_paper import extract_id_from_pdf_link


class TestNormalizeTopic:
    def test_short_topic_is_unchanged(self):
        assert normalize_topic('2024-07-30 短標題') == '2024-07-30 短標題'

    def test_long_topic_is_truncated_to_zulip_limit(self):
        """Zulip 會自行截斷過長的 topic；若資料庫存未截斷版本，問答就再也查不到論文。"""
        topic = normalize_topic('2024-07-30 ' + 'x' * 200)

        assert len(topic) <= MAX_TOPIC_LENGTH

    def test_truncation_is_idempotent(self):
        """存進資料庫的值與送到 Zulip 的值必須一致，重複正規化不能再改變結果。"""
        topic = '2024-07-30 ' + 'y' * 200

        assert normalize_topic(normalize_topic(topic)) == normalize_topic(topic)

    def test_whitespace_is_collapsed(self):
        assert normalize_topic('  a   b \n c  ') == 'a b c'

    def test_empty_input(self):
        assert normalize_topic(None) == ''
        assert normalize_topic('') == ''


class TestExtractIdFromPdfLink:
    def test_arxiv_pdf_url(self):
        assert extract_id_from_pdf_link('https://arxiv.org/pdf/2407.19672.pdf') == '2407.19672'

    def test_arxiv_url_without_extension(self):
        assert extract_id_from_pdf_link('https://arxiv.org/pdf/2407.19672') == '2407.19672'

    def test_url_with_query_string(self):
        assert extract_id_from_pdf_link('https://arxiv.org/pdf/2407.19672.pdf?download=1') == '2407.19672'

    def test_unparsable_link_returns_none(self):
        assert extract_id_from_pdf_link('https://example.com/paper.html') is None
