import Foundation
import Testing
@testable import AuraKit

struct DataSurfaceTests {
    @Test func projectionParity() throws {
        let data = SurfaceData(["Name","Group","Count"], [["a","x","10"],["b","y","1"],["c","x","2"],["d","x","2"]])
        var query = SurfaceQuery()
        query.search = "x"
        query.hidden = [1]
        query.sort = [.init(2), .init(0, descending: true)]
        let view = data.project(query)
        #expect(view.ids == [3,2,0])
        #expect(view.export(.csv) == "Name,Count\r\nd,2\r\nc,2\r\na,10")
        #expect(view.export(.tsv) == "Name\tCount\nd\t2\nc\t2\na\t10")
        #expect(view.export(.markdown).contains("| d | 2 |"))
        let rows = try JSONDecoder().decode([[String:String]].self, from: Data(view.export(.json).utf8))
        #expect(rows == [["Name":"d","Count":"2"],["Name":"c","Count":"2"],["Name":"a","Count":"10"]])
    }

    @Test func parsingAndEscaping() throws {
        #expect(SurfaceData(chart: "x,y\na,nan", language: "bar") == nil)
        #expect(SurfaceData(chart: "x,y\na,1\na,2", language: "graph") == nil)
        let chart = try #require(SurfaceData(chart: "x,y,z\na,1,2\nb,3,-4", language: "chart"))
        var query = SurfaceQuery()
        query.series = 2
        query.range = 1..<2
        #expect(chart.project(query).rows == [["b","-4"]])
        let view = SurfaceData(["x","x"], [["a,b","a|b"]]).project(.init())
        #expect(view.export(.csv).contains("\"a,b\""))
        #expect(view.export(.markdown).contains("a\\|b"))
        #expect(view.export(.json).contains("x (2)"))
    }
}

extension DataSurfaceTests {
    @Test func largeTableAndSortCycle() {
        let data = SurfaceData(["Rank","Group"], (0..<10_000).map { [String($0), $0.isMultiple(of: 2) ? "Even" : "Odd"] })
        var q = SurfaceQuery()
        q.search = "even"
        q.cycle(0)
        #expect(data.project(q).ids.first == 0)
        q.cycle(0)
        let descending = data.project(q)
        #expect(descending.ids.count == 5000)
        #expect(descending.ids.first == 9998)
        #expect(descending.export(.csv).hasPrefix("Rank,Group\r\n9998,Even"))
        let preview = SurfaceSnapshot(descending)
        #expect(preview.svg.contains("of 5000 rows"))
        #expect(!preview.svg.contains("Aura"))
        q.cycle(0)
        #expect(q.sort.isEmpty)
        q.search = "absent"
        #expect(data.project(q).export(.csv) == "Rank,Group")
    }

    @Test func boundedChart() throws {
        let rows = (1...40).map { "Row\($0)\t\($0)" }.joined(separator: "\n")
        let input = "Label\tValue\n" + rows
        let chart = try #require(SurfaceData(chart: input, language: "bar"))
        #expect(chart.rows.count == 40)
        #expect(SurfaceData(chart: input + "\nMore\t41", language: "chart") == nil)
        #expect(SurfaceData(chart: input, language: "swift") == nil)
        #expect(SurfaceData(chart: "x,y,z\na,1", language: "graph") == nil)
    }
}

extension DataSurfaceTests {
    @Test func textGraphsFromSavedReplies() throws {
        func parse(_ body: String) throws -> SurfaceData? {
            let block = try #require(Markdown.blocks("\u{60}\u{60}\u{60}\n\(body)\n\u{60}\u{60}\u{60}").first)
            guard case let .code(language) = block.kind else { return nil }
            return SurfaceData(chart: block.plainText, language: language)
        }
        let bars = """
        Sample data: widgets shipped per month (fictional)

        Jan │█████         12
        Feb │███████       19
            └────┬────┬────┬
                 5   10   15
        """
        let bar = try #require(try parse(bars))
        #expect(bar.graph == .bar)
        #expect(bar.rows == [["Jan","12"],["Feb","19"]])
        #expect(SurfaceData(chart: bars, language: "swift") == nil)
        let pie = """
        Widgets shipped per month (fictional), total 127

             UUUJJJJ
          UUUUJJJFFFF
          YYYYYMMFFFF
             AAAAMM

        J  Jan  12   9.4%
        F  Feb  19  15.0%
        M  Mar  15  11.8%
        A  Apr  27  21.3%
        Y  May  23  18.1%
        U  Jun  31  24.4%
        """
        let graph = try #require(try parse(pie))
        #expect(graph.graph == .pie)
        #expect(graph.project(.init()).pieTotal == 127)
        #expect(graph.rows.last == ["Jun","31"])
        #expect(try parse(pie.replacingOccurrences(of: "9.4%", with: "40%")) == nil)
        #expect(try parse("Jan,12\nFeb,19\nMar,13") == nil)
    }

    @Test func graphFormatsAndExport() throws {
        let series = "Month,Widgets\nJan,12\nFeb,19\nMar,15"
        let graph = try #require(SurfaceData(chart: series, language: "pie"))
        var query = SurfaceQuery()
        #expect(SurfaceSnapshot(graph.project(query)).svg.contains("<polygon"))
        query.format = .line
        #expect(SurfaceSnapshot(graph.project(query)).svg.contains("<polyline"))
        query.format = .bar
        #expect(graph.project(query).export(.csv).contains("Jan,12"))
        #expect(SurfaceData(chart: "X,Y\nA,0\nB,0", language: "pie") == nil)
        #expect(SurfaceData(chart: "X,Y\nA,-1\nB,2", language: "pie") == nil)
        let multi = try #require(SurfaceData(chart: "X,Y,Z\nA,-1,3\nB,2,1", language: "line"))
        query.format = .pie
        #expect(multi.project(query).format == .bar)
        query.series = 2
        #expect(multi.project(query).pieTotal == 4)
    }
}
